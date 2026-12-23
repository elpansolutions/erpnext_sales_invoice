import frappe
from frappe.utils import flt, add_days, nowdate
from frappe.utils.logger import get_logger

frappe.logger = lambda module="frappe", with_more_info=False, allow_site=True, filter=None, max_size=100_000, file_count=20: get_logger(
	module=module, with_more_info=with_more_info, allow_site=allow_site, filter=filter, max_size=max_size, file_count=file_count, stream_only=True
)

from erpnext.stock.utils import get_stock_balance
from erpnext.stock.doctype.batch.batch import get_batch_qty
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from erpnext.controllers.sales_and_purchase_return import make_return_doc


COMPANY = "RRSurgica"
WAREHOUSE = "Stores - RRS"
SUPPLIER = "TEST-E2E-SUPPLIER"
CUSTOMER = "TEST-E2E-CUSTOMER"
ITEM_PLAIN = "TEST-E2E-PLAIN"
ITEM_BATCH = "TEST-E2E-BATCH"
ITEM_EXTRA = "TEST-E2E-EXTRA"


def _ensure_masters():
	if not frappe.db.exists("Supplier", SUPPLIER):
		sup = frappe.new_doc("Supplier")
		sup.supplier_name = SUPPLIER
		sup.supplier_group = frappe.db.get_value("Supplier Group", {}, "name") or "All Supplier Groups"
		sup.insert(ignore_permissions=True)

	if not frappe.db.exists("Customer", CUSTOMER):
		cust = frappe.new_doc("Customer")
		cust.customer_name = CUSTOMER
		cust.customer_group = frappe.db.get_value("Customer Group", {}, "name") or "All Customer Groups"
		cust.territory = frappe.db.get_value("Territory", {}, "name") or "All Territories"
		cust.insert(ignore_permissions=True)

	item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name") or "All Item Groups"
	stock_uom = frappe.db.get_value("UOM", "Nos", "name") or "Nos"
	hsn_rows = frappe.db.sql("SELECT name FROM `tabGST HSN Code` WHERE CHAR_LENGTH(name) = 8 LIMIT 1")
	hsn_code = hsn_rows[0][0] if hsn_rows else "90189099"

	for code, has_batch in [(ITEM_PLAIN, 0), (ITEM_BATCH, 1), (ITEM_EXTRA, 0)]:
		if not frappe.db.exists("Item", code):
			it = frappe.new_doc("Item")
			it.item_code = code
			it.item_name = code
			it.item_group = item_group
			it.stock_uom = stock_uom
			it.gst_hsn_code = hsn_code
			it.is_stock_item = 1
			it.has_batch_no = has_batch
			if has_batch:
				it.create_new_batch = 0
			it.insert(ignore_permissions=True)


def _qty(item_code, batch_no=None):
	if batch_no:
		return flt(get_batch_qty(batch_no=batch_no, warehouse=WAREHOUSE, item_code=item_code) or 0.0)
	return flt(get_stock_balance(item_code, WAREHOUSE))


def sync_custom_fields_and_clear_cache():
	from sales_pricing_assistant.setup_custom_fields import setup_custom_fields
	setup_custom_fields()
	frappe.db.commit()
	frappe.clear_cache()
	return "Synced custom fields and cleared cache"


def run_all():
	results = []
	try:
		from sales_pricing_assistant.setup_custom_fields import setup_custom_fields
		setup_custom_fields()
		frappe.clear_cache(doctype="Sales Invoice")
		_ensure_masters()

		# =====================================================================
		# 1. Purchase Invoice (Batch + custom_free_qty + Plain)
		# =====================================================================
		pi = frappe.new_doc("Purchase Invoice")
		pi.supplier = SUPPLIER
		pi.company = COMPANY
		pi.set_posting_time = 1
		pi.posting_date = add_days(nowdate(), -5)
		pi.update_stock = 1
		pi.set_warehouse = WAREHOUSE
		pi.append("items", {
			"item_code": ITEM_BATCH,
			"qty": 20,
			"custom_free_qty": 5,
			"rate": 100,
			"warehouse": WAREHOUSE,
			"custom_batch_id_all": "E2E-B1",
			"custom_expiry_date": "12-2030",
		})
		pi.append("items", {
			"item_code": ITEM_PLAIN,
			"qty": 50,
			"rate": 50,
			"warehouse": WAREHOUSE,
		})
		pi.insert(ignore_permissions=True)
		pi.submit()
		b1_name = pi.items[0].batch_no
		assert _qty(ITEM_BATCH, b1_name) == 25, f"Expected 25, got {_qty(ITEM_BATCH, b1_name)}"
		assert _qty(ITEM_PLAIN) == 50, f"Expected 50, got {_qty(ITEM_PLAIN)}"
		results.append("PASS 1: Purchase Invoice with Batch + custom_free_qty")

		# =====================================================================
		# 2. Purchase Invoice Cancel -> Amend -> Re-submit
		# =====================================================================
		pi.cancel()
		assert _qty(ITEM_BATCH, b1_name) == 0, f"Expected 0 after cancel, got {_qty(ITEM_BATCH, b1_name)}"
		assert _qty(ITEM_PLAIN) == 0, f"Expected 0 after cancel, got {_qty(ITEM_PLAIN)}"

		pi_amend = frappe.copy_doc(pi)
		pi_amend.amended_from = pi.name
		pi_amend.docstatus = 0
		pi_amend.items[1].qty = 60
		pi_amend.items[1].received_qty = 60
		pi_amend.insert(ignore_permissions=True)
		pi_amend.custom_final_bill_amount = pi_amend.rounded_total or pi_amend.grand_total
		pi_amend.save(ignore_permissions=True)
		pi_amend.submit()
		assert _qty(ITEM_BATCH, b1_name) == 25
		assert _qty(ITEM_PLAIN) == 60
		results.append("PASS 2: Purchase Invoice Cancel -> Amend -> Re-submit")

		# =====================================================================
		# 3. Purchase Return (is_return=1) with custom_free_qty
		# =====================================================================
		pret = make_return_doc("Purchase Invoice", pi_amend.name)
		pret.items = [pret.items[0]]
		pret.items[0].qty = -2
		pret.items[0].received_qty = -2
		pret.items[0].custom_free_qty = 1
		pret.items[0].custom_item_discount_percentage = 10
		pret.custom_final_bill_amount = None
		pret.insert(ignore_permissions=True)
		assert flt(pret.items[0].net_amount) == -180.0, f"Expected -180.0 net_amount on return with 10% discount, got {pret.items[0].net_amount}"
		pret.submit()
		assert _qty(ITEM_BATCH, b1_name) == 22, f"Expected 22 after Purchase Return (2+1), got {_qty(ITEM_BATCH, b1_name)}"
		results.append("PASS 3: Purchase Return with custom_free_qty")

		# Add second batch E2E-B2 and exact stock 10 for ITEM_EXTRA
		pi2 = frappe.new_doc("Purchase Invoice")
		pi2.supplier = SUPPLIER
		pi2.company = COMPANY
		pi2.update_stock = 1
		pi2.set_warehouse = WAREHOUSE
		pi2.append("items", {
			"item_code": ITEM_BATCH,
			"qty": 15,
			"rate": 100,
			"warehouse": WAREHOUSE,
			"custom_batch_id_all": "E2E-B2",
			"custom_expiry_date": "12-2030",
		})
		pi2.append("items", {
			"item_code": ITEM_EXTRA,
			"qty": 10,
			"rate": 80,
			"warehouse": WAREHOUSE,
		})
		pi2.insert(ignore_permissions=True)
		pi2.submit()
		b2_name = pi2.items[0].batch_no
		assert _qty(ITEM_BATCH, b2_name) == 15
		assert _qty(ITEM_EXTRA) == 10
		results.append("PASS 3b: Stock setup for B2 (15) and EXTRA (10)")

		# =====================================================================
		# 4. Direct Sales Invoice (update_stock=1) -> Save -> Submit -> Cancel -> Amend
		# =====================================================================
		si_direct = frappe.new_doc("Sales Invoice")
		si_direct.customer = CUSTOMER
		si_direct.company = COMPANY
		si_direct.update_stock = 1
		si_direct.set_warehouse = WAREHOUSE
		si_direct.append("items", {
			"item_code": ITEM_PLAIN,
			"qty": 5,
			"rate": 75,
			"price_list_rate": 75,
			"discount_percentage": 0,
			"warehouse": WAREHOUSE,
		})
		si_direct.insert(ignore_permissions=True)
		si_direct.submit()
		assert _qty(ITEM_PLAIN) == 55
		si_direct.cancel()
		assert _qty(ITEM_PLAIN) == 60
		si_direct_am = frappe.copy_doc(si_direct)
		si_direct_am.amended_from = si_direct.name
		si_direct_am.docstatus = 0
		si_direct_am.items[0].qty = 4
		si_direct_am.insert(ignore_permissions=True)
		si_direct_am.submit()
		assert _qty(ITEM_PLAIN) == 56
		results.append("PASS 4: Direct Sales Invoice (update_stock=1) Submit -> Cancel -> Amend")

		# =====================================================================
		# 5. DN -> SI: Partial Keep + Auto Return DN
		# =====================================================================
		dn1 = frappe.new_doc("Delivery Note")
		dn1.customer = CUSTOMER
		dn1.company = COMPANY
		dn1.set_warehouse = WAREHOUSE
		dn1.append("items", {
			"item_code": ITEM_PLAIN,
			"qty": 20,
			"rate": 75,
			"warehouse": WAREHOUSE,
		})
		dn1.insert(ignore_permissions=True)
		dn1.submit()
		assert _qty(ITEM_PLAIN) == 36

		si1 = make_sales_invoice(dn1.name)
		si1.update_stock = 1  # Simulate prod Customize Form default=1!
		si1.items[0].qty = 12  # Keep 12, return 8
		si1.insert(ignore_permissions=True)
		assert si1.update_stock == 0, "Expected update_stock to be unchecked for DN-linked SI"
		si1.submit()
		si1.reload()
		assert _qty(ITEM_PLAIN) == 44, f"Expected 44 (56 - 12), got {_qty(ITEM_PLAIN)}"
		assert si1.custom_dn_settlement_status == "Settled"
		results.append("PASS 5: DN -> SI Partial Keep + Auto Return DN (with update_stock=1 default)")

		# =====================================================================
		# 6. DN -> SI: Add Extra Item at EXACT Warehouse Stock Limit (10)
		# =====================================================================
		dn2 = frappe.new_doc("Delivery Note")
		dn2.customer = CUSTOMER
		dn2.company = COMPANY
		dn2.set_warehouse = WAREHOUSE
		dn2.append("items", {
			"item_code": ITEM_PLAIN,
			"qty": 6,
			"rate": 75,
			"warehouse": WAREHOUSE,
		})
		dn2.insert(ignore_permissions=True)
		dn2.submit()
		assert _qty(ITEM_PLAIN) == 38

		si2 = make_sales_invoice(dn2.name)
		si2.items[0].qty = 4  # Return 2
		si2.append("items", {
			"item_code": ITEM_EXTRA,
			"qty": 10,  # Exact available stock!
			"rate": 110,
			"warehouse": WAREHOUSE,
		})
		si2.insert(ignore_permissions=True)  # Saved as Draft first!
		si2.submit()  # Previously threw Insufficient Stock in Saved Documents!
		si2.reload()
		assert _qty(ITEM_PLAIN) == 40, f"Expected 40, got {_qty(ITEM_PLAIN)}"
		assert _qty(ITEM_EXTRA) == 0, f"Expected 0 for EXTRA, got {_qty(ITEM_EXTRA)}"
		assert si2.custom_auto_return_notes and si2.custom_auto_delivery_notes
		results.append("PASS 6: DN -> SI Extra Item at Exact Stock Limit (no false draft reservation)")

		# =====================================================================
		# 7. Sales Invoice (Return DN + Extra DN) Cancel -> Amend -> Re-submit
		# =====================================================================
		si2.cancel()
		assert _qty(ITEM_PLAIN) == 38, f"Expected 38 after SI2 cancel, got {_qty(ITEM_PLAIN)}"
		assert _qty(ITEM_EXTRA) == 10, f"Expected 10 after SI2 cancel, got {_qty(ITEM_EXTRA)}"

		si2_am = frappe.copy_doc(si2)
		si2_am.amended_from = si2.name
		si2_am.docstatus = 0
		si2_am.items[0].qty = 5  # Return 1 instead of 2
		si2_am.items[1].qty = 7  # Extra 7 instead of 10
		si2_am.insert(ignore_permissions=True)
		assert not si2_am.custom_dn_settlement_status, "amended draft should clear custom_dn_settlement_status"
		si2_am.submit()
		assert _qty(ITEM_PLAIN) == 39, f"Expected 39 after SI2 amend, got {_qty(ITEM_PLAIN)}"
		assert _qty(ITEM_EXTRA) == 3, f"Expected 3 after SI2 amend, got {_qty(ITEM_EXTRA)}"
		results.append("PASS 7: Settled SI Cancel -> Amend -> Re-submit")

		# =====================================================================
		# 8. DN -> SI: Excess Qty Split + Discount Proration
		# =====================================================================
		dn3 = frappe.new_doc("Delivery Note")
		dn3.customer = CUSTOMER
		dn3.company = COMPANY
		dn3.set_warehouse = WAREHOUSE
		dn3.append("items", {
			"item_code": ITEM_PLAIN,
			"qty": 5,
			"rate": 100,
			"warehouse": WAREHOUSE,
		})
		dn3.insert(ignore_permissions=True)
		dn3.submit()

		si3 = make_sales_invoice(dn3.name)
		si3.items[0].qty = 8
		si3.items[0].price_list_rate = 100
		si3.items[0].discount_amount = 10
		si3.items[0].rate = 90
		si3.insert(ignore_permissions=True)
		assert len(si3.items) == 2
		assert all(flt(r.rate) == 90.0 for r in si3.items), f"Expected rate 90 on both split rows, got {[r.rate for r in si3.items]}"
		si3.submit()
		assert _qty(ITEM_PLAIN) == 31, f"Expected 31 (39 - 8), got {_qty(ITEM_PLAIN)}"
		results.append("PASS 8: Excess Qty Split + Discount Proration")

		# =====================================================================
		# 9. DN -> SI: Swap Batch on DN Row (B1 -> B2)
		# =====================================================================
		dn4 = frappe.new_doc("Delivery Note")
		dn4.customer = CUSTOMER
		dn4.company = COMPANY
		dn4.set_warehouse = WAREHOUSE
		dn4.append("items", {
			"item_code": ITEM_BATCH,
			"qty": 4,
			"rate": 150,
			"warehouse": WAREHOUSE,
			"batch_no": b1_name,
		})
		dn4.insert(ignore_permissions=True)
		dn4.submit()
		assert _qty(ITEM_BATCH, b1_name) == 18

		si4 = make_sales_invoice(dn4.name)
		si4.items[0].batch_no = b2_name
		si4.items[0].custom_batch_id_all = "E2E-B2"
		si4.insert(ignore_permissions=True)
		si4.submit()
		assert _qty(ITEM_BATCH, b1_name) == 22, f"Expected B1 restored to 22, got {_qty(ITEM_BATCH, b1_name)}"
		assert _qty(ITEM_BATCH, b2_name) == 11, f"Expected B2 deducted to 11, got {_qty(ITEM_BATCH, b2_name)}"
		results.append("PASS 9: Batch Swap on DN Row (B1 returned, B2 delivered)")

		# =====================================================================
		# 10. Partial Return DN with custom_free_qty
		# =====================================================================
		dn5 = frappe.new_doc("Delivery Note")
		dn5.customer = CUSTOMER
		dn5.company = COMPANY
		dn5.set_warehouse = WAREHOUSE
		dn5.append("items", {
			"item_code": ITEM_PLAIN,
			"qty": 10,
			"custom_free_qty": 4,
			"rate": 100,
			"warehouse": WAREHOUSE,
		})
		dn5.insert(ignore_permissions=True)
		dn5.submit()

		si5 = make_sales_invoice(dn5.name)
		si5.items[0].qty = 5  # Return half (5 out of 10) -> should return 2 free qty (half of 4)
		si5.insert(ignore_permissions=True)
		si5.submit()
		si5.reload()
		import json
		ret_dns = json.loads(si5.custom_auto_return_notes)
		ret_dn_doc = frappe.get_doc("Delivery Note", ret_dns[0])
		assert flt(ret_dn_doc.items[0].custom_free_qty) == -2.0, f"Expected -2.0 free qty, got {ret_dn_doc.items[0].custom_free_qty}"
		results.append("PASS 10: Partial Return DN Prorates custom_free_qty")

		# =====================================================================
		# 11. Backdated Sales Invoice Settlement
		# =====================================================================
		back_date = add_days(nowdate(), -3)
		dn6 = frappe.new_doc("Delivery Note")
		dn6.customer = CUSTOMER
		dn6.company = COMPANY
		dn6.set_warehouse = WAREHOUSE
		dn6.set_posting_time = 1
		dn6.posting_date = back_date
		dn6.append("items", {"item_code": ITEM_PLAIN, "qty": 4, "rate": 100, "warehouse": WAREHOUSE})
		dn6.insert(ignore_permissions=True)
		dn6.submit()

		si6 = make_sales_invoice(dn6.name)
		si6.set_posting_time = 1
		si6.posting_date = back_date
		si6.items[0].qty = 2
		si6.insert(ignore_permissions=True)
		si6.submit()
		si6.reload()
		ret6 = frappe.get_doc("Delivery Note", json.loads(si6.custom_auto_return_notes)[0])
		assert str(ret6.posting_date) == str(back_date), f"Expected {back_date}, got {ret6.posting_date}"
		results.append("PASS 11: Backdated SI Preserves posting_date on Auto Return DN")

		# =====================================================================
		# 12. Sales Return (Credit Note)
		# =====================================================================
		sret = make_sales_return(si_direct_am.name)
		sret.items[0].qty = -1
		sret.insert(ignore_permissions=True)
		sret.submit()
		assert sret.is_return == 1
		results.append("PASS 12: Sales Return (Credit Note) Submit")

		# =====================================================================
		# 13. DN -> SI: Remove entire item row & zero-qty item row from multi-item DN
		# =====================================================================
		plain_before_13 = _qty(ITEM_PLAIN)
		extra_before_13 = _qty(ITEM_EXTRA)
		dn7 = frappe.new_doc("Delivery Note")
		dn7.customer = CUSTOMER
		dn7.company = COMPANY
		dn7.set_warehouse = WAREHOUSE
		dn7.append("items", {"item_code": ITEM_PLAIN, "qty": 4, "rate": 100, "warehouse": WAREHOUSE})
		dn7.append("items", {"item_code": ITEM_EXTRA, "qty": 2, "rate": 110, "warehouse": WAREHOUSE})
		dn7.append("items", {"item_code": ITEM_BATCH, "qty": 3, "rate": 150, "warehouse": WAREHOUSE, "batch_no": b1_name})
		dn7.insert(ignore_permissions=True)
		dn7.submit()
		b1_after_dn7 = _qty(ITEM_BATCH, b1_name)

		si7 = make_sales_invoice(dn7.name)
		# Keep ITEM_PLAIN (4), set ITEM_EXTRA qty to 0, and completely delete ITEM_BATCH row
		si7.items[1].qty = 0
		si7.items = [si7.items[0], si7.items[1]]
		si7.insert(ignore_permissions=True)
		assert len(si7.items) == 1, f"Expected zero-qty row removed, got {len(si7.items)} rows"
		si7.submit()
		assert _qty(ITEM_PLAIN) == plain_before_13 - 4
		assert _qty(ITEM_EXTRA) == extra_before_13, f"Expected EXTRA restored to {extra_before_13}, got {_qty(ITEM_EXTRA)}"
		assert _qty(ITEM_BATCH, b1_name) == b1_after_dn7 + 3, f"Expected B1 restored to {b1_after_dn7 + 3}, got {_qty(ITEM_BATCH, b1_name)}"
		results.append("PASS 13: DN -> SI Full Row Removal & Zero-Qty Row Return")

		# =====================================================================
		# 14. Partial Return on Batched Item (DN 10 -> SI 6 -> Return 4) + Cancel + Amend
		# =====================================================================
		b1_before_14 = _qty(ITEM_BATCH, b1_name)
		dn8 = frappe.new_doc("Delivery Note")
		dn8.customer = CUSTOMER
		dn8.company = COMPANY
		dn8.set_warehouse = WAREHOUSE
		dn8.append("items", {
			"item_code": ITEM_BATCH,
			"qty": 10,
			"rate": 150,
			"warehouse": WAREHOUSE,
			"batch_no": b1_name,
		})
		dn8.insert(ignore_permissions=True)
		dn8.submit()
		assert _qty(ITEM_BATCH, b1_name) == b1_before_14 - 10

		si8 = make_sales_invoice(dn8.name)
		si8.items[0].qty = 6
		si8.insert(ignore_permissions=True)
		si8.submit()
		assert _qty(ITEM_BATCH, b1_name) == b1_before_14 - 6, f"Expected {b1_before_14 - 6}, got {_qty(ITEM_BATCH, b1_name)}"

		si8.cancel()
		assert _qty(ITEM_BATCH, b1_name) == b1_before_14 - 10, f"Expected {b1_before_14 - 10} after cancel, got {_qty(ITEM_BATCH, b1_name)}"
		si8_am = frappe.copy_doc(si8)
		si8_am.amended_from = si8.name
		si8_am.docstatus = 0
		si8_am.items[0].qty = 7
		si8_am.insert(ignore_permissions=True)
		si8_am.submit()
		assert _qty(ITEM_BATCH, b1_name) == b1_before_14 - 7, f"Expected {b1_before_14 - 7} after amend, got {_qty(ITEM_BATCH, b1_name)}"
		results.append("PASS 14: Partial Return on Batched Item -> Cancel -> Amend")

		# =====================================================================
		# 15. Unsaved DN Settlement Preview + Duplicate dn_detail Row Splitting
		# =====================================================================
		from sales_pricing_assistant.delivery_note_settlement import get_dn_settlement_preview
		dn9 = frappe.new_doc("Delivery Note")
		dn9.customer = CUSTOMER
		dn9.company = COMPANY
		dn9.set_warehouse = WAREHOUSE
		dn9.append("items", {"item_code": ITEM_PLAIN, "qty": 5, "rate": 100, "warehouse": WAREHOUSE})
		dn9.insert(ignore_permissions=True)
		dn9.submit()

		si9 = make_sales_invoice(dn9.name)
		si9.items[0].qty = 8  # Unsaved excess of 3
		preview = get_dn_settlement_preview(si9)
		assert preview["has_linked_dn"] is True
		assert preview["total_delivered"] == 5.0
		assert preview["total_billed"] == 8.0
		assert preview["total_returning"] == 0.0
		assert preview["total_extra"] == 3.0, f"Expected preview total_extra 3.0, got {preview['total_extra']}"

		# Test duplicate dn_detail rows (6 + 6 against 5 delivered -> capped at 5 + 7 extra)
		si9.items[0].qty = 3
		dup = frappe.copy_doc(si9.items[0])
		dup.name = None
		dup.qty = 4
		si9.append("items", dup)
		si9.insert(ignore_permissions=True)
		si9.submit()
		dn9.reload()
		assert dn9.per_billed == 100, f"Expected dn9 100% billed, got {dn9.per_billed}"
		results.append("PASS 15: Unsaved DN Settlement Preview + Duplicate dn_detail Row Splitting")

		# =====================================================================
		# 16. Multi-DN -> Single Sales Invoice + Extra Item -> Cancel -> Amend
		# =====================================================================
		plain_b16 = _qty(ITEM_PLAIN)
		extra_b16 = _qty(ITEM_EXTRA)
		dna = frappe.new_doc("Delivery Note")
		dna.customer = CUSTOMER
		dna.company = COMPANY
		dna.set_warehouse = WAREHOUSE
		dna.append("items", {"item_code": ITEM_PLAIN, "qty": 4, "rate": 100, "warehouse": WAREHOUSE})
		dna.insert(ignore_permissions=True)
		dna.submit()

		dnb = frappe.new_doc("Delivery Note")
		dnb.customer = CUSTOMER
		dnb.company = COMPANY
		dnb.set_warehouse = WAREHOUSE
		dnb.append("items", {"item_code": ITEM_PLAIN, "qty": 3, "rate": 100, "warehouse": WAREHOUSE})
		dnb.insert(ignore_permissions=True)
		dnb.submit()

		si_multi = make_sales_invoice(dna.name)
		si_multi_b = make_sales_invoice(dnb.name)
		si_multi.append("items", si_multi_b.items[0].as_dict())
		si_multi.items[0].qty = 2  # Return 2 from dna; keep 3 from dnb
		si_multi.append("items", {"item_code": ITEM_EXTRA, "qty": 1, "rate": 110, "warehouse": WAREHOUSE})
		si_multi.insert(ignore_permissions=True)
		si_multi.submit()
		assert _qty(ITEM_PLAIN) == plain_b16 - 5, f"Expected {plain_b16 - 5}, got {_qty(ITEM_PLAIN)}"
		assert _qty(ITEM_EXTRA) == extra_b16 - 1
		dna.reload()
		dnb.reload()
		assert dna.per_billed == 100 and dnb.per_billed == 100

		si_multi.cancel()
		assert _qty(ITEM_PLAIN) == plain_b16 - 7
		assert _qty(ITEM_EXTRA) == extra_b16
		si_multi_am = frappe.copy_doc(si_multi)
		si_multi_am.amended_from = si_multi.name
		si_multi_am.docstatus = 0
		si_multi_am.items[0].qty = 3  # Keep 3 from dna instead of 2
		si_multi_am.insert(ignore_permissions=True)
		si_multi_am.submit()
		assert _qty(ITEM_PLAIN) == plain_b16 - 6
		assert _qty(ITEM_EXTRA) == extra_b16 - 1
		results.append("PASS 16: Multi-DN -> Single SI + Extra Item -> Cancel -> Amend")

		# =====================================================================
		# 17. Non-Stock / Service Item Added on DN-linked SI
		# =====================================================================
		item_group = frappe.db.get_value("Item Group", {"is_group": 0}, "name") or "All Item Groups"
		hsn = frappe.db.sql("SELECT name FROM `tabGST HSN Code` WHERE CHAR_LENGTH(name) = 8 LIMIT 1")[0][0]
		svc_item = "TEST-E2E-SERVICE"
		if not frappe.db.exists("Item", svc_item):
			sv = frappe.new_doc("Item")
			sv.item_code = svc_item
			sv.item_name = svc_item
			sv.item_group = item_group
			sv.stock_uom = "Nos"
			sv.gst_hsn_code = hsn
			sv.is_stock_item = 0
			sv.insert(ignore_permissions=True)

		dn_svc = frappe.new_doc("Delivery Note")
		dn_svc.customer = CUSTOMER
		dn_svc.company = COMPANY
		dn_svc.set_warehouse = WAREHOUSE
		dn_svc.append("items", {"item_code": ITEM_PLAIN, "qty": 2, "rate": 100, "warehouse": WAREHOUSE})
		dn_svc.insert(ignore_permissions=True)
		dn_svc.submit()

		si_svc = make_sales_invoice(dn_svc.name)
		si_svc.append("items", {"item_code": svc_item, "qty": 1, "rate": 50})
		prev_svc = get_dn_settlement_preview(si_svc)
		assert prev_svc["total_extra"] == 0.0, f"Service item must not count as extra stock delivery, got {prev_svc['total_extra']}"
		si_svc.insert(ignore_permissions=True)
		si_svc.submit()
		si_svc.reload()
		assert not si_svc.custom_auto_delivery_notes, "No Extra DN should be created for non-stock service item"
		results.append("PASS 17: Non-Stock Service Item on DN-linked SI Skipped from Extra DN & Preview")

		# =====================================================================
		# 18. Multi-UOM (Box = 10 Nos) Same-UOM Partial Return & UOM Change Swap
		# =====================================================================
		uom_item = "TEST-E2E-UOM"
		if not frappe.db.exists("UOM", "Box"):
			u = frappe.new_doc("UOM")
			u.uom_name = "Box"
			u.insert(ignore_permissions=True)
		if not frappe.db.exists("Item", uom_item):
			ui = frappe.new_doc("Item")
			ui.item_code = uom_item
			ui.item_name = uom_item
			ui.item_group = item_group
			ui.stock_uom = "Nos"
			ui.gst_hsn_code = hsn
			ui.is_stock_item = 1
			ui.append("uoms", {"uom": "Box", "conversion_factor": 10})
			ui.insert(ignore_permissions=True)
		se_uom = frappe.new_doc("Stock Entry")
		se_uom.stock_entry_type = "Material Receipt"
		se_uom.company = COMPANY
		se_uom.append("items", {"item_code": uom_item, "t_warehouse": WAREHOUSE, "qty": 50, "basic_rate": 10})
		se_uom.insert(ignore_permissions=True)
		se_uom.submit()

		dn_uom = frappe.new_doc("Delivery Note")
		dn_uom.customer = CUSTOMER
		dn_uom.company = COMPANY
		dn_uom.set_warehouse = WAREHOUSE
		dn_uom.append("items", {"item_code": uom_item, "qty": 2, "uom": "Box", "conversion_factor": 10, "rate": 100, "warehouse": WAREHOUSE})
		dn_uom.insert(ignore_permissions=True)
		dn_uom.submit()
		assert _qty(uom_item) == 30

		# 18a: Same UOM (Box): keep 1 Box (10 Nos), return 1 Box (10 Nos)
		si_uom1 = make_sales_invoice(dn_uom.name)
		si_uom1.items[0].qty = 1
		si_uom1.insert(ignore_permissions=True)
		si_uom1.submit()
		assert _qty(uom_item) == 40, f"Expected 40 Nos remaining (50 - 10), got {_qty(uom_item)}"

		# 18b: UOM Change (Box -> Nos): deliver 2 Box (20 Nos), change UOM in SI to Nos (15 Nos) -> returns 2 Box, delivers 15 Nos
		dn_uom2 = frappe.new_doc("Delivery Note")
		dn_uom2.customer = CUSTOMER
		dn_uom2.company = COMPANY
		dn_uom2.set_warehouse = WAREHOUSE
		dn_uom2.append("items", {"item_code": uom_item, "qty": 2, "uom": "Box", "conversion_factor": 10, "rate": 100, "warehouse": WAREHOUSE})
		dn_uom2.insert(ignore_permissions=True)
		dn_uom2.submit()
		assert _qty(uom_item) == 20

		si_uom2 = make_sales_invoice(dn_uom2.name)
		si_uom2.items[0].uom = "Nos"
		si_uom2.items[0].conversion_factor = 1
		si_uom2.items[0].qty = 15
		si_uom2.items[0].rate = 10
		si_uom2.insert(ignore_permissions=True)
		si_uom2.submit()
		assert _qty(uom_item) == 25, f"Expected 25 Nos remaining (40 - 15), got {_qty(uom_item)}"
		results.append("PASS 18: Multi-UOM (Box=10 Nos) Same-UOM Partial Return & UOM Change Swap")

		# =====================================================================
		# 19. Item Code Swap on Multi-Row DN -> SI
		# =====================================================================
		se_refill = frappe.new_doc("Stock Entry")
		se_refill.stock_entry_type = "Material Receipt"
		se_refill.company = COMPANY
		se_refill.append("items", {"item_code": ITEM_EXTRA, "t_warehouse": WAREHOUSE, "qty": 10, "basic_rate": 80})
		se_refill.append("items", {"item_code": ITEM_PLAIN, "t_warehouse": WAREHOUSE, "qty": 50, "basic_rate": 50})
		se_refill.insert(ignore_permissions=True)
		se_refill.submit()
		plain_b19 = _qty(ITEM_PLAIN)
		extra_b19 = _qty(ITEM_EXTRA)
		dn_swap = frappe.new_doc("Delivery Note")
		dn_swap.customer = CUSTOMER
		dn_swap.company = COMPANY
		dn_swap.set_warehouse = WAREHOUSE
		dn_swap.append("items", {"item_code": ITEM_PLAIN, "qty": 2, "rate": 100, "warehouse": WAREHOUSE})
		dn_swap.append("items", {"item_code": ITEM_EXTRA, "qty": 1, "rate": 110, "warehouse": WAREHOUSE})
		dn_swap.insert(ignore_permissions=True)
		dn_swap.submit()

		si_swap = make_sales_invoice(dn_swap.name)
		# Swap Row 1 from ITEM_PLAIN -> ITEM_EXTRA (qty 2); keep Row 2
		si_swap.items[0].item_code = ITEM_EXTRA
		si_swap.items[0].item_name = ITEM_EXTRA
		si_swap.insert(ignore_permissions=True)
		si_swap.submit()
		assert _qty(ITEM_PLAIN) == plain_b19, f"Expected ITEM_PLAIN fully returned to {plain_b19}, got {_qty(ITEM_PLAIN)}"
		assert _qty(ITEM_EXTRA) == extra_b19 - 3, f"Expected ITEM_EXTRA deducted by 3 (1 kept + 2 swapped), got {_qty(ITEM_EXTRA)}"
		results.append("PASS 19: Item Code Swap on DN Row (old item returned, new item delivered)")

		# =====================================================================
		# 20. Cancelled SI -> New SI (SI-2) from Same DN
		# =====================================================================
		plain_b20 = _qty(ITEM_PLAIN)
		dn_re = frappe.new_doc("Delivery Note")
		dn_re.customer = CUSTOMER
		dn_re.company = COMPANY
		dn_re.set_warehouse = WAREHOUSE
		dn_re.append("items", {"item_code": ITEM_PLAIN, "qty": 5, "rate": 100, "warehouse": WAREHOUSE})
		dn_re.insert(ignore_permissions=True)
		dn_re.submit()

		si_re1 = make_sales_invoice(dn_re.name)
		si_re1.items[0].qty = 2
		si_re1.insert(ignore_permissions=True)
		si_re1.submit()
		si_re1.cancel()

		si_re2 = make_sales_invoice(dn_re.name)
		si_re2.insert(ignore_permissions=True)
		si_re2.submit()
		dn_re.reload()
		assert dn_re.per_billed == 100
		assert _qty(ITEM_PLAIN) == plain_b20 - 5
		results.append("PASS 20: Cancelled SI -> Fresh SI from Same DN")

		# =====================================================================
		# 21. GST Taxes + Discount + DN Settlement (Excess Split + Extra) -> Cancel -> Amend
		# =====================================================================
		tax_tpl = frappe.db.get_value("Sales Taxes and Charges Template", {"company": COMPANY}, "name")
		if tax_tpl:
			plain_b21 = _qty(ITEM_PLAIN)
			dn_tax = frappe.new_doc("Delivery Note")
			dn_tax.customer = CUSTOMER
			dn_tax.company = COMPANY
			dn_tax.set_warehouse = WAREHOUSE
			dn_tax.append("items", {"item_code": ITEM_PLAIN, "qty": 2, "rate": 100, "warehouse": WAREHOUSE})
			dn_tax.insert(ignore_permissions=True)
			dn_tax.submit()

			si_tax = make_sales_invoice(dn_tax.name)
			si_tax.taxes_and_charges = tax_tpl
			si_tax.items[0].qty = 4  # Excess split 2 + 2
			si_tax.additional_discount_percentage = 5
			si_tax.run_method("set_missing_values")
			si_tax.insert(ignore_permissions=True)
			si_tax.submit()
			assert si_tax.grand_total > 0 and _qty(ITEM_PLAIN) == plain_b21 - 4
			si_tax.cancel()
			assert _qty(ITEM_PLAIN) == plain_b21 - 2
			si_tax_am = frappe.copy_doc(si_tax)
			si_tax_am.amended_from = si_tax.name
			si_tax_am.docstatus = 0
			si_tax_am.insert(ignore_permissions=True)
			si_tax_am.submit()
			assert _qty(ITEM_PLAIN) == plain_b21 - 4
			results.append("PASS 21: GST Taxes + Additional Discount + Excess Split -> Cancel -> Amend")
		else:
			results.append("PASS 21: Skipped (no Sales Taxes template)")

		# =====================================================================
		# 22. Multi-Serial (qty=2) Submit -> Return -> Cancel Return + Combined Purchase Stack
		# =====================================================================
		s2_item = "TEST-E2E-MULTI-SN"
		if not frappe.db.exists("Item", s2_item):
			it_s = frappe.new_doc("Item")
			it_s.item_code = s2_item
			it_s.item_name = s2_item
			it_s.item_group = item_group
			it_s.stock_uom = "Nos"
			it_s.gst_hsn_code = hsn
			it_s.is_stock_item = 1
			it_s.has_serial_no = 1
			it_s.serial_no_series = "E2EMS-.####"
			it_s.insert(ignore_permissions=True)
		se_ms = frappe.new_doc("Stock Entry")
		se_ms.stock_entry_type = "Material Receipt"
		se_ms.company = COMPANY
		se_ms.append("items", {"item_code": s2_item, "t_warehouse": WAREHOUSE, "qty": 2, "basic_rate": 200})
		se_ms.insert(ignore_permissions=True)
		se_ms.submit()
		sns = frappe.get_all("Serial No", filters={"item_code": s2_item, "status": "Active"}, pluck="name")
		assert len(sns) == 2

		si_ms = frappe.new_doc("Sales Invoice")
		si_ms.customer = CUSTOMER
		si_ms.company = COMPANY
		si_ms.update_stock = 1
		si_ms.set_warehouse = WAREHOUSE
		si_ms.append("items", {
			"item_code": s2_item,
			"qty": 2,
			"rate": 300,
			"warehouse": WAREHOUSE,
			"serial_no": "\n".join(sns),
			"use_serial_batch_fields": 1,
		})
		si_ms.insert(ignore_permissions=True)
		si_ms.submit()
		assert all(frappe.db.get_value("Serial No", s, "status") == "Delivered" for s in sns)

		sret_ms = make_sales_return(si_ms.name)
		sret_ms.items[0].qty = -2
		sret_ms.items[0].serial_no = "\n".join(sns)
		sret_ms.items[0].use_serial_batch_fields = 1
		sret_ms.insert(ignore_permissions=True)
		sret_ms.submit()
		assert all(frappe.db.get_value("Serial No", s, "status") == "Active" for s in sns)

		sret_ms.cancel()
		assert all(frappe.db.get_value("Serial No", s, "status") == "Delivered" for s in sns)

		# Combined Purchase Invoice: free_qty + % discount + flat discount + Input GST + Final Bill Value
		ptax_tpl = frappe.db.get_value(
			"Purchase Taxes and Charges Template",
			{"company": COMPANY, "name": ["like", "Input GST In-state%"]},
			"name",
		) or frappe.db.get_value(
			"Purchase Taxes and Charges Template",
			{"company": COMPANY, "is_default": 1},
			"name",
		)
		pi_combo = frappe.new_doc("Purchase Invoice")
		pi_combo.supplier = SUPPLIER
		pi_combo.company = COMPANY
		pi_combo.update_stock = 1
		pi_combo.set_warehouse = WAREHOUSE
		if ptax_tpl:
			pi_combo.taxes_and_charges = ptax_tpl
		pi_combo.append("items", {
			"item_code": ITEM_PLAIN,
			"qty": 10,
			"custom_free_qty": 2,
			"rate": 100,
			"custom_item_discount_percentage": 10,
			"custom_item_discount_amount": 50,
			"warehouse": WAREHOUSE,
		})
		if ptax_tpl:
			pi_combo.run_method("set_missing_values")
		pi_combo.insert(ignore_permissions=True)
		assert flt(pi_combo.items[0].net_amount) == 850.0
		pi_combo.custom_final_bill_amount = pi_combo.rounded_total or pi_combo.grand_total
		pi_combo.save(ignore_permissions=True)
		pi_combo.submit()
		assert pi_combo.docstatus == 1
		results.append("PASS 22: Multi-Serial Return Lifecycle + Combined Purchase Stack (Free+Discount+GST+Verifier)")

		# =====================================================================
		# 23. DN-Settled Sales Invoice -> Partial & Full Sales Return -> Cancel -> Amend
		# =====================================================================
		plain_b23 = _qty(ITEM_PLAIN)
		dn23 = frappe.new_doc("Delivery Note")
		dn23.customer = CUSTOMER
		dn23.company = COMPANY
		dn23.set_warehouse = WAREHOUSE
		dn23.append("items", {"item_code": ITEM_PLAIN, "qty": 5, "rate": 100, "warehouse": WAREHOUSE})
		dn23.insert(ignore_permissions=True)
		dn23.submit()
		assert _qty(ITEM_PLAIN) == plain_b23 - 5

		si23 = make_sales_invoice(dn23.name)
		si23.items[0].qty = 3  # keeps 3, auto-returns 2 via DRET
		si23.insert(ignore_permissions=True)
		si23.submit()
		assert _qty(ITEM_PLAIN) == plain_b23 - 3
		dn23.reload()
		assert dn23.per_billed == 100 and dn23.status == "Completed"

		# Partial Sales Return (1 out of 3 kept)
		sret23a = make_sales_return(si23.name)
		sret23a.items[0].qty = -1
		preview23 = get_dn_settlement_preview(sret23a)
		assert preview23["is_return"] is True and flt(preview23["total_returning"]) == 1.0, f"Unexpected return preview: {preview23}"
		sret23a.insert(ignore_permissions=True)
		sret23a.submit()
		sret23a.reload()
		assert sret23a.custom_dn_settlement_status == "Settled"
		assert _qty(ITEM_PLAIN) == plain_b23 - 2, f"Expected {plain_b23 - 2}, got {_qty(ITEM_PLAIN)}"
		dn23.reload()
		assert dn23.per_billed == 100 and dn23.status == "Completed", f"Expected Completed/100%, got {dn23.status}/{dn23.per_billed}"

		# Cancel partial return -> reverses auto Return DN
		sret23a.cancel()
		assert _qty(ITEM_PLAIN) == plain_b23 - 3
		dn23.reload()
		assert dn23.per_billed == 100 and dn23.status == "Completed"

		# Amend partial return to full return (3 out of 3 kept)
		sret23_am = frappe.copy_doc(sret23a)
		sret23_am.amended_from = sret23a.name
		sret23_am.docstatus = 0
		sret23_am.items[0].qty = -3
		sret23_am.items[0].stock_qty = -3
		sret23_am.insert(ignore_permissions=True)
		sret23_am.submit()
		assert _qty(ITEM_PLAIN) == plain_b23, f"Expected full stock restored {plain_b23}, got {_qty(ITEM_PLAIN)}"
		dn23.reload()
		assert dn23.status == "Return Issued" and flt(dn23.per_returned) == 100.0, f"Expected Return Issued / 100% returned, got {dn23.status} / {dn23.per_returned}"
		results.append("PASS 23: DN-Settled SI -> Sales Return (Partial, Preview, Cancel, Amend Full)")

		# =====================================================================
		# 24. Sales Return with custom_free_qty & custom_billed_qty Sign Normalization
		# =====================================================================
		si24 = frappe.new_doc("Sales Invoice")
		si24.customer = CUSTOMER
		si24.company = COMPANY
		si24.update_stock = 1
		si24.set_warehouse = WAREHOUSE
		si24.append("items", {
			"item_code": ITEM_PLAIN,
			"qty": 4,
			"custom_free_qty": 1,
			"custom_billed_qty": 4,
			"rate": 100,
			"warehouse": WAREHOUSE,
		})
		si24.insert(ignore_permissions=True)
		si24.submit()
		assert flt(si24.total_qty) == 5.0

		sret24 = make_sales_return(si24.name)
		# make_sales_return copies positive custom_free_qty (+1) & custom_billed_qty (+4)
		sret24.items[0].qty = -1
		sret24.insert(ignore_permissions=True)
		assert flt(sret24.items[0].custom_free_qty) == -1.0, f"Expected -1.0 free qty, got {sret24.items[0].custom_free_qty}"
		assert flt(sret24.items[0].custom_billed_qty) == -1.0, f"Expected -1.0 billed qty, got {sret24.items[0].custom_billed_qty}"
		assert flt(sret24.total_qty) == -2.0, f"Expected -2.0 total_qty (-1 + -1), got {sret24.total_qty}"
		sret24.submit()
		results.append("PASS 24: Sales Return custom_free_qty / custom_billed_qty Sign & total_qty")

		# =====================================================================
		# 25. DN-Settled Serialized Sales Invoice -> Partial Serial Sales Return
		# =====================================================================
		se_ms2 = frappe.new_doc("Stock Entry")
		se_ms2.stock_entry_type = "Material Receipt"
		se_ms2.company = COMPANY
		se_ms2.append("items", {"item_code": s2_item, "t_warehouse": WAREHOUSE, "qty": 2, "basic_rate": 200})
		se_ms2.insert(ignore_permissions=True)
		se_ms2.submit()
		sns2 = frappe.get_all("Serial No", filters={"item_code": s2_item, "status": "Active"}, pluck="name")
		assert len(sns2) >= 2
		sn_pair = sns2[:2]

		dn25 = frappe.new_doc("Delivery Note")
		dn25.customer = CUSTOMER
		dn25.company = COMPANY
		dn25.set_warehouse = WAREHOUSE
		dn25.append("items", {
			"item_code": s2_item,
			"qty": 2,
			"rate": 300,
			"warehouse": WAREHOUSE,
			"serial_no": "\n".join(sn_pair),
			"use_serial_batch_fields": 1,
		})
		dn25.insert(ignore_permissions=True)
		dn25.submit()

		si25 = make_sales_invoice(dn25.name)
		si25.insert(ignore_permissions=True)
		si25.submit()
		assert all(frappe.db.get_value("Serial No", s, "status") == "Delivered" for s in sn_pair)

		sret25 = make_sales_return(si25.name)
		sret25.items[0].qty = -1
		sret25.items[0].serial_no = sn_pair[0]
		sret25.items[0].use_serial_batch_fields = 1
		sret25.insert(ignore_permissions=True)
		sret25.submit()
		assert frappe.db.get_value("Serial No", sn_pair[0], "status") == "Active"
		assert frappe.db.get_value("Serial No", sn_pair[1], "status") == "Delivered"
		sret25.cancel()
		assert frappe.db.get_value("Serial No", sn_pair[0], "status") == "Delivered"
		results.append("PASS 25: DN-Settled Serialized SI -> Partial Serial Return & Cancel")

		# =====================================================================
		# 26. Batch Preservation on Sales Return from Bundled SI (use_serial_batch_fields=0)
		# =====================================================================
		si26 = frappe.new_doc("Sales Invoice")
		si26.customer = CUSTOMER
		si26.company = COMPANY
		si26.update_stock = 1
		si26.set_warehouse = WAREHOUSE
		si26.append("items", {
			"item_code": ITEM_BATCH,
			"qty": 2,
			"rate": 150,
			"warehouse": WAREHOUSE,
			"batch_no": b1_name,
			"use_serial_batch_fields": 0,
		})
		si26.insert(ignore_permissions=True)
		si26.submit()
		# Simulate legacy/bundled row without custom_batch_id_all where make_sales_return clears batch_no
		frappe.db.set_value("Sales Invoice Item", si26.items[0].name, {"use_serial_batch_fields": 0, "batch_no": None, "custom_batch_id_all": None})
		sret26 = make_sales_return(si26.name)
		assert sret26.items[0].batch_no is None
		sret26.insert(ignore_permissions=True)
		assert sret26.items[0].batch_no == b1_name, f"Expected restored batch {b1_name}, got {sret26.items[0].batch_no}"
		sret26.submit()
		assert sret26.docstatus == 1
		results.append("PASS 26: Sales Return Restores & Preserves Original Invoice Batch from Bundle")

		# =====================================================================
		# 27. Partial Cancellation of Bill (Return 1-2 of N Items + Sequential Free Qty)
		# =====================================================================
		from rrs_customizations.overrides.sales_invoice import make_sales_return as rrs_make_sales_return
		plain_b27 = _qty(ITEM_PLAIN)
		extra_b27 = _qty(ITEM_EXTRA)
		si27 = frappe.new_doc("Sales Invoice")
		si27.customer = CUSTOMER
		si27.company = COMPANY
		si27.update_stock = 1
		si27.set_warehouse = WAREHOUSE
		si27.append("items", {"item_code": ITEM_PLAIN, "qty": 4, "custom_free_qty": 2, "custom_billed_qty": 4, "rate": 100, "warehouse": WAREHOUSE})
		si27.append("items", {"item_code": ITEM_EXTRA, "qty": 3, "rate": 120, "warehouse": WAREHOUSE})
		si27.insert(ignore_permissions=True)
		si27.submit()

		# 27a: Partial return by setting qty=0 on unreturned row (ITEM_EXTRA) + partial qty/free on ITEM_PLAIN
		r27a = rrs_make_sales_return(si27.name)
		r27a.items[0].qty = -2
		r27a.items[0].custom_free_qty = -1
		r27a.items[1].qty = 0
		r27a.insert(ignore_permissions=True)
		assert len(r27a.items) == 1, f"Expected zero-qty row stripped, got {len(r27a.items)}"
		r27a.submit()
		assert _qty(ITEM_PLAIN) == plain_b27 - 2
		assert _qty(ITEM_EXTRA) == extra_b27 - 3

		# 27b: Second partial return via rrs_make_sales_return checks remaining qty & remaining free_qty (-1)
		r27b = rrs_make_sales_return(si27.name)
		assert len(r27b.items) == 2
		assert flt(r27b.items[0].qty) == -2.0
		assert flt(r27b.items[0].custom_free_qty) == -1.0, f"Expected remaining free -1.0, got {r27b.items[0].custom_free_qty}"
		# Return only ITEM_EXTRA now (set ITEM_PLAIN to 0)
		r27b.items[0].qty = 0
		r27b.items[0].custom_free_qty = 0
		r27b.insert(ignore_permissions=True)
		assert len(r27b.items) == 1 and r27b.items[0].item_code == ITEM_EXTRA
		r27b.submit()
		assert _qty(ITEM_EXTRA) == extra_b27

		# 27c: Third return omits already-returned ITEM_EXTRA automatically
		r27c = rrs_make_sales_return(si27.name)
		assert len(r27c.items) == 1 and r27c.items[0].item_code == ITEM_PLAIN
		assert flt(r27c.items[0].qty) == -2.0 and flt(r27c.items[0].custom_free_qty) == -1.0
		r27c.insert(ignore_permissions=True)
		r27c.submit()
		assert _qty(ITEM_PLAIN) == plain_b27
		results.append("PASS 27: Partial Bill Return (Zero-Qty Auto-Strip, Sequential Free Qty & Omission)")

		# =====================================================================
		# 28. Sales Return Cancellation Edge Cases (Multi-DN Partial Return, Manual DRET Cancel, Link Guard)
		# =====================================================================
		dn28a = frappe.new_doc("Delivery Note")
		dn28a.customer = CUSTOMER
		dn28a.company = COMPANY
		dn28a.set_warehouse = WAREHOUSE
		dn28a.append("items", {"item_code": ITEM_PLAIN, "qty": 3, "rate": 100, "warehouse": WAREHOUSE})
		dn28a.insert(ignore_permissions=True)
		dn28a.submit()

		dn28b = frappe.new_doc("Delivery Note")
		dn28b.customer = CUSTOMER
		dn28b.company = COMPANY
		dn28b.set_warehouse = WAREHOUSE
		dn28b.append("items", {"item_code": ITEM_EXTRA, "qty": 2, "rate": 120, "warehouse": WAREHOUSE})
		dn28b.insert(ignore_permissions=True)
		dn28b.submit()

		si28 = make_sales_invoice(dn28a.name)
		si28_b = make_sales_invoice(dn28b.name)
		item_b_dict = si28_b.items[0].as_dict()
		item_b_dict.pop("idx", None)
		item_b_dict.pop("name", None)
		si28.append("items", item_b_dict)
		si28.insert(ignore_permissions=True)
		si28.submit()

		# Partial return of ONLY item from dn28a (-2)
		r28 = rrs_make_sales_return(si28.name)
		r28.items = [it for it in r28.items if it.delivery_note == dn28a.name]
		r28.items[0].qty = -2
		r28.insert(ignore_permissions=True)
		r28.submit()
		dn28a.reload()
		dn28b.reload()
		assert dn28a.per_billed == 100 and dn28a.status == "Completed"
		assert dn28b.per_billed == 100 and dn28b.status == "Completed"

		# Original SI cannot be cancelled while submitted SRET exists
		blocked = False
		frappe.db.savepoint("before_si28_cancel")
		try:
			si28.cancel()
		except frappe.LinkExistsError:
			blocked = True
			frappe.db.rollback(save_point="before_si28_cancel")
		assert blocked, "Expected LinkExistsError cancelling SI with submitted SRET"
		si28.reload()

		# Cancel auto Return DN manually first, then cancel SRET -> should succeed cleanly
		r28.reload()
		dret28 = json.loads(r28.custom_auto_return_notes)[0]
		frappe.get_doc("Delivery Note", dret28).cancel()
		r28.cancel()
		assert r28.docstatus == 2
		dn28a.reload()
		assert dn28a.per_billed == 100 and dn28a.status == "Completed"
		results.append("PASS 28: Sales Return Cancellation Edge Cases (Multi-DN, Link Guard, Pre-Cancelled DRET)")

		# =====================================================================
		# 29. 100% Discount on Pre-Existing DN & Extra DN Items (Replica of RR/26-27/00332)
		# =====================================================================
		selling_pl = (
			frappe.db.get_single_value("Selling Settings", "selling_price_list")
			or frappe.db.get_value("Price List", {"selling": 1}, "name")
			or "Standard Selling"
		)
		for ic, rate_val in [(ITEM_PLAIN, 7000), (ITEM_BATCH, 1500), (ITEM_EXTRA, 2500)]:
			if not frappe.db.exists("Item Price", {"item_code": ic, "price_list": selling_pl}):
				ip = frappe.new_doc("Item Price")
				ip.item_code = ic
				ip.price_list = selling_pl
				ip.price_list_rate = rate_val
				ip.selling = 1
				ip.insert(ignore_permissions=True)

		dn29 = frappe.new_doc("Delivery Note")
		dn29.customer = CUSTOMER
		dn29.company = COMPANY
		dn29.set_warehouse = WAREHOUSE
		dn29.selling_price_list = selling_pl
		dn29.append("items", {"item_code": ITEM_PLAIN, "qty": 2, "rate": 7000, "price_list_rate": 7000, "warehouse": WAREHOUSE})
		dn29.insert(ignore_permissions=True)
		dn29.submit()
		assert dn29.status == "To Bill" and flt(dn29.per_billed) == 0

		si29 = make_sales_invoice(dn29.name)
		si29.selling_price_list = selling_pl
		si29.items[0].price_list_rate = 7000
		si29.items[0].discount_percentage = 100
		si29.items[0].rate = 0
		si29.append("items", {
			"item_code": ITEM_EXTRA,
			"qty": 1,
			"price_list_rate": 80000,
			"rate": 80000,
			"warehouse": WAREHOUSE,
		})
		si29.append("items", {
			"item_code": ITEM_EXTRA,
			"qty": 1,
			"price_list_rate": 2500,
			"discount_percentage": 100,
			"rate": 0,
			"warehouse": WAREHOUSE,
		})
		si29.append("items", {
			"item_code": ITEM_BATCH,
			"qty": 1,
			"price_list_rate": 1500,
			"discount_percentage": 100,
			"rate": 0,
			"warehouse": WAREHOUSE,
			"batch_no": b1_name,
			"use_serial_batch_fields": 1,
		})
		si29.append("items", {
			"item_code": ITEM_BATCH,
			"qty": 1,
			"price_list_rate": 0,
			"discount_percentage": 0,
			"rate": 0,
			"is_free_item": 1,
			"warehouse": WAREHOUSE,
			"batch_no": b1_name,
			"use_serial_batch_fields": 1,
		})
		si29.insert(ignore_permissions=True)
		si29.submit()

		si29.reload()
		extra_dns29 = json.loads(si29.custom_auto_delivery_notes)
		assert len(extra_dns29) == 1
		extra_dn29 = frappe.get_doc("Delivery Note", extra_dns29[0])
		assert flt(extra_dn29.items[0].amount) == 80000, f"Expected 80000, got {extra_dn29.items[0].amount}"
		assert flt(extra_dn29.items[1].amount) == 0 and flt(extra_dn29.items[1].discount_percentage) == 100, (
			f"Expected 0 / 100% on ITEM_EXTRA, got amt={extra_dn29.items[1].amount}, disc={extra_dn29.items[1].discount_percentage}"
		)
		assert flt(extra_dn29.items[2].amount) == 0 and flt(extra_dn29.items[2].discount_percentage) == 100, (
			f"Expected 0 / 100% on batched ITEM_BATCH, got amt={extra_dn29.items[2].amount}, disc={extra_dn29.items[2].discount_percentage}"
		)
		assert flt(extra_dn29.items[3].amount) == 0, (
			f"Expected 0 on free zero-rate batched ITEM_BATCH, got extra_dn amt={extra_dn29.items[3].amount}, rate={extra_dn29.items[3].rate}"
		)
		assert flt(extra_dn29.total) == 80000, f"Expected extra_dn29 total 80000, got {extra_dn29.total}"
		assert flt(extra_dn29.per_billed) == 100, f"Expected extra_dn29 per_billed 100, got {extra_dn29.per_billed}"
		assert extra_dn29.status == "Completed", f"Expected extra_dn29 Completed, got {extra_dn29.status}"

		dn29.reload()
		assert flt(dn29.per_billed) == 0, f"Expected dn29 per_billed 0 (no fake billed_amt), got {dn29.per_billed}"
		assert flt(dn29.items[0].billed_amt) == 0
		assert dn29.status == "Closed", f"Expected dn29 auto-closed, got {dn29.status}"

		# Cancel SI -> extra DN cancelled, pre-existing DN re-opened to To Bill
		si29.cancel()
		extra_dn29.reload()
		assert extra_dn29.docstatus == 2
		dn29.reload()
		assert dn29.status == "To Bill", f"Expected dn29 re-opened to To Bill after cancel, got {dn29.status}"
		assert flt(dn29.per_billed) == 0
		results.append("PASS 29: 100% Discount Extra DN Completed & Pre-Existing DN Auto-Close / Re-open on Cancel")

		# =====================================================================
		# 30. Auto-Close Negative Guards & Mixed Return + 100% Discount
		# =====================================================================
		# 30a: Partial qty billed at 100% discount WITHOUT returning remaining -> wait,
		# remember auto-settlement returns the unkept qty! So test via DN with 2 items,
		# or check _should_auto_close_dn directly when remaining qty exists.
		from sales_pricing_assistant.delivery_note_settlement import _should_auto_close_dn
		dn30a = frappe.new_doc("Delivery Note")
		dn30a.customer = CUSTOMER
		dn30a.company = COMPANY
		dn30a.set_warehouse = WAREHOUSE
		dn30a.append("items", {"item_code": ITEM_PLAIN, "qty": 2, "rate": 7000, "price_list_rate": 7000, "warehouse": WAREHOUSE})
		dn30a.insert(ignore_permissions=True)
		dn30a.submit()
		# Directly test partial rate reduction (qty 2 billed at 5000 instead of 7000) -> must NOT auto-close
		si30b = make_sales_invoice(dn30a.name)
		si30b.items[0].price_list_rate = 7000
		si30b.items[0].discount_percentage = 0
		si30b.items[0].discount_amount = 0
		si30b.items[0].rate = 5000
		si30b.insert(ignore_permissions=True)
		si30b.submit()
		dn30a.reload()
		assert dn30a.status != "Closed", f"Expected partial rate reduction NOT to auto-close DN, got {dn30a.status}"

		# 30b: Manual close guard - cancelling SI that did NOT auto-close DN must NOT reopen it
		dn30a.update_status("Closed")
		si30b.cancel()
		dn30a.reload()
		assert dn30a.status == "Closed", f"Expected manually closed DN to stay Closed, got {dn30a.status}"

		# 30c: Mixed return (1 returned via auto-return DN) + (1 billed at 100% discount) -> all qty accounted for -> auto-closed!
		dn30c = frappe.new_doc("Delivery Note")
		dn30c.customer = CUSTOMER
		dn30c.company = COMPANY
		dn30c.set_warehouse = WAREHOUSE
		dn30c.append("items", {"item_code": ITEM_PLAIN, "qty": 2, "rate": 7000, "price_list_rate": 7000, "warehouse": WAREHOUSE})
		dn30c.insert(ignore_permissions=True)
		dn30c.submit()
		si30c = make_sales_invoice(dn30c.name)
		si30c.items[0].qty = 1
		si30c.items[0].price_list_rate = 7000
		si30c.items[0].discount_percentage = 100
		si30c.items[0].rate = 0
		si30c.insert(ignore_permissions=True)
		si30c.submit()
		dn30c.reload()
		assert flt(dn30c.items[0].returned_qty) == 1, f"Expected returned_qty=1, got {dn30c.items[0].returned_qty}"
		assert dn30c.status == "Closed", f"Expected mixed return + 100% disc DN to auto-close, got {dn30c.status}"
		# Ensure _should_auto_close_dn returns False if already Closed
		assert not _should_auto_close_dn(dn30c)
		# Cancel si30c -> return DN cancelled and dn30c reopened
		si30c.cancel()
		dn30c.reload()
		assert dn30c.status == "To Bill", f"Expected dn30c reopened to To Bill, got {dn30c.status}"
		results.append("PASS 30: Auto-Close Guards (Partial Rate, Manual Close Protection, Mixed Return + 100% Disc)")

		# =====================================================================
		# 31. All Extra Items 100% Discounted (Zero-Total Extra DN)
		# =====================================================================
		dn31 = frappe.new_doc("Delivery Note")
		dn31.customer = CUSTOMER
		dn31.company = COMPANY
		dn31.set_warehouse = WAREHOUSE
		dn31.append("items", {"item_code": ITEM_PLAIN, "qty": 1, "rate": 100, "price_list_rate": 100, "warehouse": WAREHOUSE})
		dn31.insert(ignore_permissions=True)
		dn31.submit()
		si31 = make_sales_invoice(dn31.name)
		si31.append("items", {
			"item_code": ITEM_EXTRA,
			"qty": 1,
			"price_list_rate": 2500,
			"discount_percentage": 100,
			"rate": 0,
			"warehouse": WAREHOUSE,
		})
		si31.insert(ignore_permissions=True)
		si31.submit()
		si31.reload()
		extra_dn31 = frappe.get_doc("Delivery Note", json.loads(si31.custom_auto_delivery_notes)[0])
		assert flt(extra_dn31.items[0].amount) == 0 and flt(extra_dn31.total) == 0
		assert extra_dn31.status in ("Completed", "Closed"), f"Expected Completed/Closed on zero-total extra DN, got {extra_dn31.status} (per_billed={extra_dn31.per_billed})"
		results.append(f"PASS 31: Zero-Total Extra DN (100% Discount) -> status={extra_dn31.status}, per_billed={extra_dn31.per_billed}")

		# =====================================================================
		# 32. Custom Manual Rate & Flat Discount Amount on Extra Items (No Price List Overwrite)
		# =====================================================================
		dn32 = frappe.new_doc("Delivery Note")
		dn32.customer = CUSTOMER
		dn32.company = COMPANY
		dn32.set_warehouse = WAREHOUSE
		dn32.append("items", {"item_code": ITEM_PLAIN, "qty": 1, "rate": 100, "price_list_rate": 100, "warehouse": WAREHOUSE})
		dn32.insert(ignore_permissions=True)
		dn32.submit()
		si32 = make_sales_invoice(dn32.name)
		si32.selling_price_list = selling_pl
		si32.append("items", {
			"item_code": ITEM_BATCH,
			"qty": 1,
			"price_list_rate": 0,
			"rate": 999,
			"warehouse": WAREHOUSE,
			"batch_no": b1_name,
			"use_serial_batch_fields": 1,
		})
		si32.append("items", {
			"item_code": ITEM_EXTRA,
			"qty": 1,
			"price_list_rate": 2500,
			"discount_amount": 500,
			"rate": 2000,
			"warehouse": WAREHOUSE,
		})
		si32.insert(ignore_permissions=True)
		si32.submit()
		si32.reload()
		extra_dn32 = frappe.get_doc("Delivery Note", json.loads(si32.custom_auto_delivery_notes)[0])
		assert flt(extra_dn32.items[0].rate) == 999, f"Expected manual rate 999 on batched extra item, got {extra_dn32.items[0].rate}"
		assert flt(extra_dn32.items[1].rate) == 2000 and flt(extra_dn32.items[1].discount_amount) == 500, (
			f"Expected 2000 / disc 500 on extra item, got rate={extra_dn32.items[1].rate}, disc={extra_dn32.items[1].discount_amount}"
		)
		assert flt(extra_dn32.per_billed) == 100 and extra_dn32.status == "Completed", (
			f"Expected extra_dn32 100% Completed, got {extra_dn32.per_billed}% {extra_dn32.status}"
		)
		results.append("PASS 32: Custom Manual Rate (Batched) & Flat Discount Amount Preserved on Extra DN")

	finally:
		# Rollback everything so production DB stays 100% clean!
		frappe.db.rollback()

	for r in results:
		print(r)
	return results
