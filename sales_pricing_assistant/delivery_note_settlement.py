import json
import frappe
from frappe import _
from frappe.utils import flt, cstr, cint
from erpnext.controllers.sales_and_purchase_return import make_return_doc


def _get_already_returned_stock(dni_name):
	already_returned_res = frappe.db.sql(
		"""
		SELECT COALESCE(SUM(ABS(COALESCE(NULLIF(dni.stock_qty, 0), dni.qty * COALESCE(dni.conversion_factor, 1.0)))), 0)
		FROM `tabDelivery Note Item` dni
		INNER JOIN `tabDelivery Note` dn ON dni.parent = dn.name
		WHERE dn.docstatus = 1 AND dn.is_return = 1 AND dni.dn_detail = %s
		""",
		dni_name,
	)
	return flt(already_returned_res[0][0]) if already_returned_res else 0.0


def validate_sales_invoice_delivery_note(doc, method=None, quiet=False):
	"""
	Validates Sales Invoice when items are linked to a Delivery Note:
	1. Ensures update_stock is 0 if items come from a Delivery Note.
	2. Automatically cleans up zero/negative quantity rows (or zero rows on returns).
	3. Automatically splits any excess quantity above the Delivery Note quantity into
	   an extra item row (unlinked to DN) so ERPNext does not raise an over-billing error,
	   and the excess can be delivered via an automatic Delivery Note on submit.
	"""
	if not doc.get("items"):
		return

	# Clear stale settlement metadata on draft/amended invoices (including returns)
	if doc.docstatus == 0 and doc.get("amended_from"):
		doc.custom_dn_settlement_status = None
		doc.custom_auto_return_notes = None
		doc.custom_auto_delivery_notes = None

	# Clear stale links to cancelled Delivery Notes (e.g. when amending a cancelled Sales Invoice)
	for row in doc.items:
		if row.delivery_note and frappe.db.get_value("Delivery Note", row.delivery_note, "docstatus") == 2:
			row.delivery_note = None
			row.dn_detail = None

	has_dn_linked = any(item.delivery_note for item in doc.items)
	if not has_dn_linked:
		return

	# On Sales Return linked to Delivery Note(s), ensure update_stock matches DN-settled workflow (0)
	# and optionally strip zero-qty unreturned rows if at least one row has negative qty.
	if doc.is_return:
		if cint(doc.update_stock) == 1:
			ref_update_stock = 0
			if doc.return_against:
				ref_update_stock = cint(frappe.db.get_value("Sales Invoice", doc.return_against, "update_stock") or 0)
			if not ref_update_stock:
				doc.update_stock = 0
				if not quiet:
					frappe.msgprint(
						_(
							"Note: 'Update Stock' was unchecked because this Sales Return is linked to Delivery Note(s). "
							"Returned items will be restored to stock via automatic Return Delivery Note(s) upon submission."
						),
						indicator="orange",
						alert=True,
					)

		has_negative = any(flt(r.qty) < 0 for r in doc.items)
		if has_negative:
			cleaned_ret = [
				r for r in doc.items
				if flt(r.qty) != 0 or flt(r.get("custom_free_qty") or 0) != 0
			]
			if len(cleaned_ret) != len(doc.items):
				for idx, it in enumerate(cleaned_ret):
					it.idx = idx + 1
				doc.items = cleaned_ret
		return

	# If update_stock is ticked, uncheck it because stock was already deducted by DN
	# and settlement will handle return and extra stock movements automatically.
	if cint(doc.update_stock) == 1:
		doc.update_stock = 0
		if not quiet:
			frappe.msgprint(
				_(
					"Note: 'Update Stock' was unchecked because this invoice is linked to Delivery Note(s). "
					"Stock returns for unkept items and deliveries for extra items will be handled automatically upon submission."
				),
				indicator="orange",
				alert=True,
			)

	# Clean up zero-qty rows and split excess quantities
	cleaned_items = []
	items_added = []
	remaining_dn_qty = {}

	for row in doc.items:
		qty = flt(row.qty)
		if qty <= 0:
			continue  # Exclude row with 0 or negative qty; will be treated as fully returned

		if row.delivery_note and row.dn_detail:
			dn_item = frappe.db.get_value(
				"Delivery Note Item",
				row.dn_detail,
				["qty", "stock_qty", "uom", "conversion_factor", "batch_no", "item_code", "serial_and_batch_bundle"],
				as_dict=True,
			)
			if dn_item:
				# If item_code or batch was changed from the original delivered item
				is_item_changed = dn_item.item_code and row.item_code and row.item_code != dn_item.item_code
				dn_batches = set()
				if dn_item.batch_no:
					dn_batches.add(dn_item.batch_no)
				elif dn_item.serial_and_batch_bundle:
					bundle_batches = frappe.get_all(
						"Serial and Batch Entry",
						filters={"parent": dn_item.serial_and_batch_bundle},
						pluck="batch_no",
					)
					dn_batches.update(b for b in bundle_batches if b)
				is_batch_changed = bool(dn_batches and row.batch_no and row.batch_no not in dn_batches)
				is_uom_changed = dn_item.uom and row.uom and row.uom != dn_item.uom
				if is_item_changed or is_batch_changed or is_uom_changed:
					# Keep row.delivery_note so settlement still knows the source DN to return from,
					# while clearing dn_detail marks this row as an extra item to be re-delivered.
					row.dn_detail = None
					row.sales_order = None
					row.so_detail = None
					cleaned_items.append(row)
					continue

				# Check remaining unbilled DN item quantity (normalized to stock_qty if UOM changed)
				dn_cf = flt(dn_item.conversion_factor or 1.0)
				row_cf = flt(row.conversion_factor or 1.0)
				if row.dn_detail not in remaining_dn_qty:
					remaining_dn_qty[row.dn_detail] = flt(dn_item.stock_qty) if dn_item.stock_qty else (flt(dn_item.qty) * dn_cf)
				avail_dn_stock_qty = max(0.0, remaining_dn_qty[row.dn_detail])
				avail_dn_qty = avail_dn_stock_qty / row_cf if row_cf else avail_dn_stock_qty

				if avail_dn_qty <= 0:
					row.delivery_note = None
					row.dn_detail = None
					row.sales_order = None
					row.so_detail = None
					if hasattr(row, "custom_free_qty"):
						row.custom_free_qty = 0
					cleaned_items.append(row)
					continue

				if qty > avail_dn_qty:
					excess_qty = qty - avail_dn_qty
					remaining_dn_qty[row.dn_detail] = 0.0
					# Cap this row at remaining delivered qty
					row.qty = avail_dn_qty
					row.stock_qty = avail_dn_qty * row_cf
					row.amount = flt(row.qty) * flt(row.rate or 0.0)
					row.base_amount = flt(row.qty) * flt(row.base_rate or row.rate or 0.0)
					cleaned_items.append(row)

					# Create extra row for excess
					excess_row = frappe.copy_doc(row)
					excess_row.name = None
					excess_row.qty = excess_qty
					excess_row.stock_qty = flt(excess_qty) * row_cf
					excess_row.amount = flt(excess_qty) * flt(row.rate or 0.0)
					excess_row.base_amount = flt(excess_qty) * flt(row.base_rate or row.rate or 0.0)
					excess_row.delivery_note = None
					excess_row.dn_detail = None
					excess_row.sales_order = None
					excess_row.so_detail = None
					if hasattr(excess_row, "custom_free_qty"):
						excess_row.custom_free_qty = 0
					items_added.append(excess_row)
					continue

				remaining_dn_qty[row.dn_detail] -= qty * row_cf

		cleaned_items.append(row)

	if items_added:
		cleaned_items.extend(items_added)
		for idx, it in enumerate(cleaned_items):
			it.idx = idx + 1
		if not quiet:
			frappe.msgprint(
				_(
					"Quantities exceeding the original Delivery Note were automatically split into extra item rows. "
					"These extra items will be delivered automatically upon submission."
				),
				indicator="blue",
				alert=True,
			)

	doc.items = cleaned_items


def _settle_sales_return_delivery_notes(doc):
	"""
	For a Sales Return (is_return=1) against a DN-settled Sales Invoice (update_stock=0):
	Creates and submits Return Delivery Note(s) for the returned stock quantities so
	inventory is accurately restored and Delivery Note returned/billing status stays consistent.
	"""
	if cint(doc.update_stock) == 1 or not doc.get("items"):
		return

	linked_dns = list(
		dict.fromkeys(
			item.delivery_note
			for item in doc.items
			if item.delivery_note and item.dn_detail and flt(item.qty) < 0
		)
	)
	if not linked_dns:
		return

	auto_return_notes = []
	remaining_returnable_by_dni = {}

	for dn_name in linked_dns:
		if not frappe.db.exists("Delivery Note", dn_name):
			continue
		dn = frappe.get_doc("Delivery Note", dn_name)
		if dn.docstatus != 1:
			continue

		dn_items_by_name = {dni.name: dni for dni in dn.items}
		return_map = {}

		for item in doc.items:
			if item.delivery_note != dn_name or not item.dn_detail or flt(item.qty) >= 0:
				continue
			if not frappe.get_cached_value("Item", item.item_code, "is_stock_item"):
				continue
			dni = dn_items_by_name.get(item.dn_detail)
			if not dni or flt(dni.qty) <= 0:
				continue

			dni_cf = flt(dni.conversion_factor or 1.0)
			delivered_stock_qty = flt(dni.stock_qty) if dni.stock_qty else (flt(dni.qty) * dni_cf)
			if dni.name not in remaining_returnable_by_dni:
				already_ret = _get_already_returned_stock(dni.name)
				remaining_returnable_by_dni[dni.name] = max(0.0, delivered_stock_qty - already_ret)

			avail_stock = remaining_returnable_by_dni[dni.name]
			row_cf = flt(item.conversion_factor or 1.0)
			req_stock = abs(flt(item.qty)) * row_cf
			to_ret_stock = min(req_stock, avail_stock)
			if to_ret_stock <= 0.0001:
				continue

			remaining_returnable_by_dni[dni.name] -= to_ret_stock
			ret_qty_dn_uom = to_ret_stock / dni_cf if dni_cf else to_ret_stock

			info = return_map.setdefault(
				dni.name,
				{"qty": 0.0, "free_qty": 0.0, "serial_nos": [], "batch_no": None},
			)
			info["qty"] += ret_qty_dn_uom

			raw_free = abs(flt(item.get("custom_free_qty") or 0.0))
			if raw_free > 0:
				free_ratio = (to_ret_stock / req_stock) if req_stock > 0 else 1.0
				free_stock = raw_free * row_cf * free_ratio
				info["free_qty"] += (free_stock / dni_cf if dni_cf else free_stock)

			raw_sn = (item.get("serial_no") or "").strip()
			if raw_sn:
				for line in raw_sn.replace(",", "\n").splitlines():
					s = line.strip()
					if s and s not in info["serial_nos"]:
						info["serial_nos"].append(s)

			if item.get("batch_no") and not info["batch_no"]:
				info["batch_no"] = item.batch_no

		if not return_map:
			continue

		ret_dn = make_return_doc("Delivery Note", dn_name)
		ret_dn.__init__(ret_dn.as_dict())

		valid_ret_items = []
		for row in ret_dn.items:
			if row.dn_detail in return_map:
				info = return_map[row.dn_detail]
				ret_qty = flt(info["qty"])
				row.qty = -ret_qty
				row.stock_qty = -ret_qty * flt(row.conversion_factor or 1.0)
				row.amount = -ret_qty * flt(row.rate or 0.0)
				row.base_amount = -ret_qty * flt(row.base_rate or row.rate or 0.0)
				if hasattr(row, "custom_free_qty"):
					row.custom_free_qty = -abs(flt(info["free_qty"])) if info["free_qty"] > 0 else 0.0
				if info["serial_nos"]:
					row.serial_no = "\n".join(info["serial_nos"])
					if hasattr(row, "use_serial_batch_fields"):
						row.use_serial_batch_fields = 1
				if info["batch_no"]:
					row.batch_no = info["batch_no"]
					if hasattr(row, "use_serial_batch_fields"):
						row.use_serial_batch_fields = 1
				if (row.batch_no or row.serial_no) and hasattr(row, "use_serial_batch_fields"):
					row.use_serial_batch_fields = 1
				valid_ret_items.append(row)

		if not valid_ret_items:
			continue

		ret_dn.items = valid_ret_items
		ret_dn.set_posting_time = 1
		ret_dn.posting_date = doc.posting_date
		ret_dn.posting_time = doc.posting_time
		ret_dn.remarks = (
			f"Auto-settlement: Return of items from {dn_name} against Sales Return {doc.name}"
		)
		ret_dn.flags.ignore_permissions = True
		ret_dn.insert()
		ret_dn.submit()

		auto_return_notes.append(ret_dn.name)
		doc.add_comment(
			"Comment",
			f"Auto-created and submitted Return Delivery Note <a href='/app/delivery-note/{ret_dn.name}'><b>{ret_dn.name}</b></a> for {len(valid_ret_items)} returned item(s). Stock has been restored to inventory.",
		)

	if auto_return_notes:
		doc.custom_auto_return_notes = json.dumps(auto_return_notes)
		doc.custom_dn_settlement_status = "Settled"


def settle_delivery_note_before_submit(doc, method=None):
	"""
	Runs in before_submit of Sales Invoice:
	1. For each linked Delivery Note:
	   Calculates items/quantities that were NOT kept (delivered - already_returned - billed).
	   Creates and submits a Return Delivery Note (is_return = 1) for the difference.
	   This returns returned items (e.g. 450 out of 500) back to inventory immediately!
	2. For extra items (items without delivery_note):
	   Creates and submits a new Delivery Note for the extra items so stock is deducted.
	   Links the Sales Invoice extra item rows to the new Delivery Note.
	3. Records the created document names in custom fields for audit and cancellation.
	4. For Sales Return (is_return=1) linked to DN(s): creates & submits Return DN(s) for returned items.
	"""
	if not doc.get("items"):
		return

	if doc.is_return:
		_settle_sales_return_delivery_notes(doc)
		return

	# Collect all unique linked delivery notes
	linked_dns = list(dict.fromkeys(item.delivery_note for item in doc.items if item.delivery_note))
	if not linked_dns:
		return

	auto_return_notes = []
	auto_delivery_notes = []

	# 1. Process Returns for each linked Delivery Note
	for dn_name in linked_dns:
		if not frappe.db.exists("Delivery Note", dn_name):
			continue

		dn = frappe.get_doc("Delivery Note", dn_name)
		if dn.docstatus != 1:
			continue
		return_items_to_add = []

		for dni in dn.items:
			delivered_qty = flt(dni.qty)
			if delivered_qty <= 0:
				continue
			dni_cf = flt(dni.conversion_factor or 1.0)
			delivered_stock_qty = flt(dni.stock_qty) if dni.stock_qty else (delivered_qty * dni_cf)

			# Calculate already returned stock qty against this DN item
			already_returned_stock = _get_already_returned_stock(dni.name)

			# Calculate already billed stock qty in other submitted non-return invoices
			already_billed_res = frappe.db.sql(
				"""
				SELECT COALESCE(SUM(COALESCE(NULLIF(sii.stock_qty, 0), sii.qty * COALESCE(sii.conversion_factor, 1.0))), 0)
				FROM `tabSales Invoice Item` sii
				INNER JOIN `tabSales Invoice` si ON sii.parent = si.name
				WHERE si.docstatus = 1 AND si.is_return = 0 AND si.name != %s AND sii.dn_detail = %s
				""",
				(doc.name, dni.name),
			)
			already_billed_stock = flt(already_billed_res[0][0]) if already_billed_res else 0.0

			# Calculate currently billed stock qty in this invoice
			current_billed_stock = sum(
				flt(item.qty) * flt(item.conversion_factor or 1.0)
				for item in doc.items
				if item.dn_detail == dni.name and item.delivery_note == dn_name
			)

			# Net quantity (in DN item UOM) that needs to be returned to stock
			stock_qty_to_return = delivered_stock_qty - (already_returned_stock + already_billed_stock + current_billed_stock)
			qty_to_return = stock_qty_to_return / dni_cf if dni_cf else stock_qty_to_return

			if qty_to_return > 0.0001:
				return_items_to_add.append((dni, qty_to_return))

		if return_items_to_add:
			return_map = {dni.name: ret_qty for dni, ret_qty in return_items_to_add}
			ret_dn = make_return_doc("Delivery Note", dn_name)
			ret_dn.__init__(ret_dn.as_dict())

			valid_ret_items = []
			for row in ret_dn.items:
				if row.dn_detail in return_map:
					ret_qty = return_map[row.dn_detail]
					orig_qty = abs(flt(row.qty))
					row.qty = -flt(ret_qty)
					row.stock_qty = -flt(ret_qty) * flt(row.conversion_factor or 1.0)
					row.amount = -flt(ret_qty) * flt(row.rate or 0.0)
					row.base_amount = -flt(ret_qty) * flt(row.base_rate or row.rate or 0.0)
					if hasattr(row, "custom_free_qty") and flt(row.custom_free_qty) != 0:
						free_ratio = abs(flt(row.custom_free_qty)) / orig_qty if orig_qty > 0 else 0
						row.custom_free_qty = -abs(flt(ret_qty * free_ratio))
					valid_ret_items.append(row)

			ret_dn.items = valid_ret_items
			ret_dn.set_posting_time = 1
			ret_dn.posting_date = doc.posting_date
			ret_dn.posting_time = doc.posting_time
			ret_dn.remarks = (
				f"Auto-settlement: Return of unkept items from {dn_name} against Sales Invoice {doc.name}"
			)
			ret_dn.flags.ignore_permissions = True
			ret_dn.insert()
			ret_dn.submit()

			auto_return_notes.append(ret_dn.name)
			doc.add_comment(
				"Comment",
				f"Auto-created and submitted Return Delivery Note <a href='/app/delivery-note/{ret_dn.name}'><b>{ret_dn.name}</b></a> for {len(return_items_to_add)} unkept item(s). Stock has been returned to inventory.",
			)

	# 2. Process Extra Items (items without delivery_note or without dn_detail)
	extra_items = [
		item
		for item in doc.items
		if (not item.delivery_note or not item.dn_detail)
		and flt(item.qty) > 0
		and frappe.get_cached_value("Item", item.item_code, "is_stock_item")
	]

	if extra_items:
		extra_dn = frappe.new_doc("Delivery Note")
		extra_dn.customer = doc.customer
		extra_dn.company = doc.company
		extra_dn.set_posting_time = 1
		extra_dn.posting_date = doc.posting_date
		extra_dn.posting_time = doc.posting_time
		extra_dn.set_warehouse = doc.set_warehouse or extra_items[0].warehouse
		if getattr(doc, "selling_price_list", None):
			extra_dn.selling_price_list = doc.selling_price_list
		if getattr(doc, "currency", None):
			extra_dn.currency = doc.currency
		if getattr(doc, "conversion_rate", None):
			extra_dn.conversion_rate = doc.conversion_rate
		if getattr(doc, "price_list_currency", None):
			extra_dn.price_list_currency = doc.price_list_currency
		if getattr(doc, "plc_conversion_rate", None):
			extra_dn.plc_conversion_rate = doc.plc_conversion_rate
		extra_dn.ignore_pricing_rule = 1
		extra_dn.flags.ignore_pricing_rule = True
		extra_dn.remarks = (
			f"Auto-settlement: Extra items delivered with Sales Invoice {doc.name}"
		)

		extra_row_map = []
		for item in extra_items:
			dni = extra_dn.append("items", {})
			dni.item_code = item.item_code
			dni.item_name = item.item_name
			dni.description = item.description
			dni.qty = item.qty
			item_rate = flt(item.rate)
			item_plr = flt(item.get("price_list_rate"))
			item_disc_pct = flt(item.get("discount_percentage"))
			item_disc_amt = flt(item.get("discount_amount"))
			dni.price_list_rate = item_plr if item_plr else (item_rate if item_rate > 0 and not item_disc_pct and not item_disc_amt else 0.0)
			if item.get("margin_type"):
				dni.margin_type = item.margin_type
				dni.margin_rate_or_amount = flt(item.get("margin_rate_or_amount"))
			dni.discount_percentage = item_disc_pct
			dni.discount_amount = item_disc_amt
			dni.rate = item_rate
			dni.amount = flt(item.amount)
			dni.is_free_item = cint(item.get("is_free_item"))
			if item_rate == 0:
				if dni.price_list_rate > 0 and not dni.discount_percentage and not dni.discount_amount:
					dni.discount_percentage = 100.0
					dni.discount_amount = dni.price_list_rate
				elif not dni.price_list_rate and not dni.discount_percentage and not dni.discount_amount:
					# Prevent AccountsController.set_missing_item_details from overwriting
					# an explicit zero rate from the Price List on batched items.
					dni.is_free_item = 1
			dni.warehouse = item.warehouse or extra_dn.set_warehouse
			dni.batch_no = item.batch_no
			dni.serial_no = item.serial_no
			if hasattr(dni, "use_serial_batch_fields") and (dni.batch_no or dni.serial_no):
				dni.use_serial_batch_fields = 1
			dni.uom = item.uom
			dni.stock_uom = item.stock_uom
			dni.conversion_factor = item.conversion_factor or 1.0
			if hasattr(item, "custom_batch_id_all") and item.custom_batch_id_all:
				dni.custom_batch_id_all = item.custom_batch_id_all
			if hasattr(item, "custom_free_qty") and item.custom_free_qty:
				dni.custom_free_qty = item.custom_free_qty
			extra_row_map.append((item, dni))

		extra_dn.flags.ignore_permissions = True
		extra_dn.insert()
		extra_dn.submit()

		auto_delivery_notes.append(extra_dn.name)

		# Link the extra items in this Sales Invoice to the new Delivery Note!
		for inv_item, dn_item in extra_row_map:
			inv_item.delivery_note = extra_dn.name
			inv_item.dn_detail = dn_item.name

		doc.add_comment(
			"Comment",
			f"Auto-created and submitted Delivery Note <a href='/app/delivery-note/{extra_dn.name}'><b>{extra_dn.name}</b></a> for extra items. Stock has been deducted from inventory.",
		)

	# 3. Store references in doc fields
	if auto_return_notes:
		doc.custom_auto_return_notes = json.dumps(auto_return_notes)
	if auto_delivery_notes:
		doc.custom_auto_delivery_notes = json.dumps(auto_delivery_notes)
	if auto_return_notes or auto_delivery_notes:
		doc.custom_dn_settlement_status = "Settled"


def _should_auto_close_dn(dn):
	"""
	Return True if every item row on a submitted non-return Delivery Note has
	100% of its delivered quantity accounted for via submitted non-return Sales
	Invoices and/or submitted Return Delivery Notes, yet per_billed < 100
	because one or more rows were billed at 100% discount / zero rate.
	"""
	if not dn or dn.docstatus != 1 or cint(dn.is_return) == 1:
		return False
	if dn.status in ("Completed", "Closed", "Cancelled", "Stopped", "Return Issued"):
		return False
	if flt(dn.per_billed) >= 100:
		return False
	if not dn.items:
		return False

	has_zero_rate_invoiced = False
	has_any_invoiced = False

	for dni in dn.items:
		delivered_stock = (
			flt(dni.stock_qty)
			if dni.stock_qty
			else (flt(dni.qty) * flt(dni.conversion_factor or 1.0))
		)
		if delivered_stock <= 0.0001:
			continue

		already_returned = _get_already_returned_stock(dni.name)
		invoiced_rows = frappe.db.sql(
			"""
			SELECT
				COALESCE(NULLIF(sii.stock_qty, 0), sii.qty * COALESCE(sii.conversion_factor, 1.0)) AS stock_qty,
				sii.rate,
				sii.amount,
				sii.discount_percentage
			FROM `tabSales Invoice Item` sii
			INNER JOIN `tabSales Invoice` si ON sii.parent = si.name
			WHERE si.docstatus = 1 AND si.is_return = 0 AND sii.dn_detail = %s
			""",
			dni.name,
			as_dict=True,
		)
		invoiced_stock = sum(flt(r.stock_qty) for r in invoiced_rows)
		remaining_stock = delivered_stock - already_returned - invoiced_stock

		if remaining_stock > 0.0001:
			return False

		if invoiced_stock > 0.0001:
			has_any_invoiced = True
			if flt(dni.billed_amt) < flt(dni.amount) - 0.01:
				if any(flt(r.rate) == 0 or flt(r.discount_percentage) >= 100 for r in invoiced_rows):
					has_zero_rate_invoiced = True
				else:
					# Short-billed due to partial rate reduction, not 100% discount / zero rate.
					return False

	return has_any_invoiced and has_zero_rate_invoiced


def settle_delivery_note_on_submit(doc, method=None):
	"""
	Runs in on_submit of Sales Invoice:
	Recalculates billing status and percentages for all linked Delivery Notes
	so they cleanly reach 100% (Completed) or Return Issued.
	If a pre-existing Delivery Note has all quantities invoiced/returned but
	per_billed < 100 strictly because of 100% discount / zero rate rows,
	auto-close it so it no longer appears as To Bill.
	"""
	if not doc.get("items"):
		return

	linked_dns = list(dict.fromkeys(item.delivery_note for item in doc.items if item.delivery_note))
	for dn_name in linked_dns:
		if frappe.db.exists("Delivery Note", dn_name):
			try:
				dn = frappe.get_doc("Delivery Note", dn_name)
				dn.update_billing_status()
				if not doc.is_return and flt(dn.base_net_total) == 0 and flt(dn.per_billed) < 100:
					doc.update_billing_status_for_zero_amount_refdoc("Delivery Note")
					dn.reload()
					dn.set_status(update=True)
				if not doc.is_return and _should_auto_close_dn(dn):
					dn.update_status("Closed")
					doc.add_comment(
						"Comment",
						f"Auto-closed Delivery Note <b>{dn_name}</b>: all quantities billed/returned (100% discount / zero rate on Sales Invoice {doc.name}).",
					)
					dn.add_comment(
						"Comment",
						f"Auto-closed upon submission of Sales Invoice <a href='/app/sales-invoice/{doc.name}'><b>{doc.name}</b></a> (all quantities billed/returned with 100% discount / zero rate).",
					)
			except Exception:
				pass


def settle_delivery_note_on_cancel(doc, method=None):
	"""
	Runs in on_cancel of Sales Invoice:
	Cancels all auto-created Return Delivery Notes and Extra Delivery Notes
	so stock movements are completely and accurately reversed, and re-opens
	any pre-existing Delivery Notes that were auto-closed by this invoice.
	"""
	# 1. Cancel Auto Return Delivery Notes
	return_notes = []
	if getattr(doc, "custom_auto_return_notes", None):
		try:
			return_notes = json.loads(doc.custom_auto_return_notes)
		except Exception:
			return_notes = [n.strip() for n in doc.custom_auto_return_notes.split(",") if n.strip()]

	for ret_name in return_notes:
		if frappe.db.exists("Delivery Note", ret_name):
			status = frappe.db.get_value("Delivery Note", ret_name, "docstatus")
			if status == 1:
				ret_doc = frappe.get_doc("Delivery Note", ret_name)
				ret_doc.flags.ignore_permissions = True
				ret_doc.cancel()
				doc.add_comment(
					"Comment",
					f"Cancelled auto-created Return Delivery Note <b>{ret_name}</b> upon cancellation of this invoice.",
				)

	# 2. Cancel Auto Extra Delivery Notes
	extra_notes = []
	if getattr(doc, "custom_auto_delivery_notes", None):
		try:
			extra_notes = json.loads(doc.custom_auto_delivery_notes)
		except Exception:
			extra_notes = [n.strip() for n in doc.custom_auto_delivery_notes.split(",") if n.strip()]

	for extra_name in extra_notes:
		if frappe.db.exists("Delivery Note", extra_name):
			status = frappe.db.get_value("Delivery Note", extra_name, "docstatus")
			if status == 1:
				extra_doc = frappe.get_doc("Delivery Note", extra_name)
				extra_doc.flags.ignore_permissions = True
				extra_doc.cancel()
				doc.add_comment(
					"Comment",
					f"Cancelled auto-created Extra Delivery Note <b>{extra_name}</b> upon cancellation of this invoice.",
				)

		# Clear links on Sales Invoice Item rows pointing to the cancelled Extra Delivery Note
		# so amending this Sales Invoice does not fail with CancelledLinkError.
		for row in doc.get("items", []):
			if row.delivery_note == extra_name:
				row.delivery_note = None
				row.dn_detail = None
				frappe.db.set_value(
					"Sales Invoice Item",
					row.name,
					{"delivery_note": None, "dn_detail": None},
					update_modified=False,
				)

	# 3. Re-open any pre-existing Delivery Note that was auto-closed by this invoice
	if not doc.is_return and doc.get("items"):
		extra_set = set(extra_notes)
		linked_dns = list(
			dict.fromkeys(
				item.delivery_note
				for item in doc.items
				if item.delivery_note and item.delivery_note not in extra_set
			)
		)
		for dn_name in linked_dns:
			if not frappe.db.exists("Delivery Note", dn_name):
				continue
			was_auto_closed = frappe.db.exists(
				"Comment",
				{
					"reference_doctype": "Sales Invoice",
					"reference_name": doc.name,
					"content": ["like", f"%Auto-closed Delivery Note <b>{dn_name}</b>%"],
				},
			)
			if not was_auto_closed:
				continue
			try:
				dn = frappe.get_doc("Delivery Note", dn_name)
				if dn.docstatus == 1 and dn.status == "Closed":
					dn.update_status("Submitted")
					dn.update_billing_status()
					dn.set_status(update=True)
					doc.add_comment(
						"Comment",
						f"Re-opened Delivery Note <b>{dn_name}</b> upon cancellation of Sales Invoice {doc.name}.",
					)
					dn.add_comment(
						"Comment",
						f"Re-opened upon cancellation of Sales Invoice <a href='/app/sales-invoice/{doc.name}'><b>{doc.name}</b></a>.",
					)
			except Exception:
				pass

	if doc.is_return and doc.get("items"):
		linked_dns = list(dict.fromkeys(item.delivery_note for item in doc.items if item.delivery_note))
		for dn_name in linked_dns:
			if frappe.db.exists("Delivery Note", dn_name):
				try:
					dn = frappe.get_doc("Delivery Note", dn_name)
					dn.update_billing_status()
				except Exception:
					pass


@frappe.whitelist()
def get_dn_settlement_preview(doc):
	"""
	API for the UI preview dialog:
	Calculates and returns a preview of what will be returned to stock
	and what extra items will be delivered when this invoice is submitted.
	"""
	if isinstance(doc, str):
		doc = frappe.get_doc(json.loads(doc))
	else:
		doc = frappe.get_doc(doc.as_dict())

	validate_sales_invoice_delivery_note(doc, quiet=True)

	linked_dns = list(dict.fromkeys(item.delivery_note for item in doc.get("items", []) if item.delivery_note))
	if not linked_dns:
		return {
			"has_linked_dn": False,
			"message": _("No items are linked to a Delivery Note.")
		}

	if doc.is_return:
		items_summary = []
		total_delivered = 0.0
		total_billed = 0.0
		total_returning = 0.0
		remaining_by_dni = {}

		for item in doc.get("items", []):
			if not item.delivery_note or not item.dn_detail or flt(item.qty) >= 0:
				continue
			if not frappe.get_cached_value("Item", item.item_code, "is_stock_item"):
				continue
			dni = frappe.db.get_value(
				"Delivery Note Item",
				item.dn_detail,
				["name", "parent", "item_code", "item_name", "qty", "stock_qty", "conversion_factor", "batch_no", "warehouse"],
				as_dict=True,
			)
			if not dni:
				continue
			dni_cf = flt(dni.conversion_factor or 1.0)
			delivered_qty = flt(dni.qty)
			delivered_stock = flt(dni.stock_qty) if dni.stock_qty else (delivered_qty * dni_cf)
			if dni.name not in remaining_by_dni:
				remaining_by_dni[dni.name] = max(0.0, delivered_stock - _get_already_returned_stock(dni.name))
			avail_stock = remaining_by_dni[dni.name]
			req_stock = abs(flt(item.qty)) * flt(item.conversion_factor or 1.0)
			to_ret_stock = min(req_stock, avail_stock)
			remaining_by_dni[dni.name] -= to_ret_stock
			ret_qty = to_ret_stock / dni_cf if dni_cf else to_ret_stock

			total_delivered += delivered_qty
			total_billed += abs(flt(item.qty))
			total_returning += ret_qty
			items_summary.append({
				"dn_name": item.delivery_note,
				"item_code": item.item_code,
				"item_name": item.item_name,
				"batch_no": item.batch_no or dni.batch_no or "",
				"warehouse": item.warehouse or dni.warehouse,
				"delivered_qty": delivered_qty,
				"billed_qty": abs(flt(item.qty)),
				"return_qty": ret_qty,
				"status": "Sales Return" if ret_qty > 0 else "Already Returned",
			})

		return {
			"has_linked_dn": True,
			"is_return": True,
			"delivery_notes": linked_dns,
			"items_summary": items_summary,
			"extra_items": [],
			"total_delivered": total_delivered,
			"total_billed": total_billed,
			"total_returning": total_returning,
			"total_extra": 0.0,
		}

	items_summary = []
	total_delivered = 0.0
	total_billed = 0.0
	total_returning = 0.0
	total_extra = 0.0

	for dn_name in linked_dns:
		if not frappe.db.exists("Delivery Note", dn_name):
			continue

		dn = frappe.get_doc("Delivery Note", dn_name)
		for dni in dn.items:
			delivered_qty = flt(dni.qty)
			if delivered_qty <= 0:
				continue
			dni_cf = flt(dni.conversion_factor or 1.0)
			delivered_stock_qty = flt(dni.stock_qty) if dni.stock_qty else (delivered_qty * dni_cf)

			already_returned_stock = _get_already_returned_stock(dni.name)

			already_billed_res = frappe.db.sql(
				"""
				SELECT COALESCE(SUM(COALESCE(NULLIF(sii.stock_qty, 0), sii.qty * COALESCE(sii.conversion_factor, 1.0))), 0)
				FROM `tabSales Invoice Item` sii
				INNER JOIN `tabSales Invoice` si ON sii.parent = si.name
				WHERE si.docstatus = 1 AND si.is_return = 0 AND si.name != %s AND sii.dn_detail = %s
				""",
				(doc.name or "", dni.name),
			)
			already_billed_stock = flt(already_billed_res[0][0]) if already_billed_res else 0.0

			current_billed_stock = sum(
				flt(item.qty) * flt(item.conversion_factor or 1.0)
				for item in doc.get("items", [])
				if item.dn_detail == dni.name and item.delivery_note == dn_name
			)
			current_billed = current_billed_stock / dni_cf if dni_cf else current_billed_stock

			stock_qty_to_return = delivered_stock_qty - (already_returned_stock + already_billed_stock + current_billed_stock)
			qty_to_return = max(0.0, stock_qty_to_return / dni_cf if dni_cf else stock_qty_to_return)

			total_delivered += delivered_qty
			total_billed += current_billed
			total_returning += qty_to_return

			items_summary.append({
				"dn_name": dn_name,
				"item_code": dni.item_code,
				"item_name": dni.item_name,
				"batch_no": dni.batch_no or "",
				"warehouse": dni.warehouse,
				"delivered_qty": delivered_qty,
				"billed_qty": current_billed,
				"return_qty": qty_to_return,
				"status": "Kept" if qty_to_return == 0 else ("Partially Kept" if current_billed > 0 else "Fully Returned")
			})

	# Extra items (stock items only, matching settle_delivery_note_before_submit)
	extra_items_list = []
	for item in doc.get("items", []):
		if (
			(not item.delivery_note or not item.dn_detail)
			and flt(item.qty) > 0
			and frappe.get_cached_value("Item", item.item_code, "is_stock_item")
		):
			qty = flt(item.qty)
			total_extra += qty
			total_billed += qty
			extra_items_list.append({
				"item_code": item.item_code,
				"item_name": item.item_name,
				"batch_no": item.batch_no or "",
				"warehouse": item.warehouse or doc.set_warehouse or "",
				"qty": qty,
				"rate": item.rate or 0.0
			})

	return {
		"has_linked_dn": True,
		"delivery_notes": linked_dns,
		"items_summary": items_summary,
		"extra_items": extra_items_list,
		"total_delivered": total_delivered,
		"total_billed": total_billed,
		"total_returning": total_returning,
		"total_extra": total_extra
	}
