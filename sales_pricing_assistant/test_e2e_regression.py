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

	finally:
		# Rollback everything so production DB stays 100% clean!
		frappe.db.rollback()

	for r in results:
		print(r)
	return results
