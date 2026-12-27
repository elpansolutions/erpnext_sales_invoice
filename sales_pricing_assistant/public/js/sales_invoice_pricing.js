// Ensure ControlLink seamlessly handles selecting Batch from search dropdown without losing value on blur
(function () {
    if (window.__spa_link_batch_patched) return;
    window.__spa_link_batch_patched = true;

    if (frappe.ui && frappe.ui.form && frappe.ui.form.ControlLink) {
        let orig_setup_awesomeplete = frappe.ui.form.ControlLink.prototype.setup_awesomeplete;
        frappe.ui.form.ControlLink.prototype.setup_awesomeplete = function () {
            orig_setup_awesomeplete.apply(this, arguments);
            let me = this;
            if (this.$input) {
                this.$input.data("control_link", me);
                this.$input.on("awesomplete-select", function (e) {
                    me.selected = true;
                    var o = e.originalEvent;
                    if (o && o.text && o.text.value) {
                        var item = me.awesomplete.get_item(o.text.value);
                        if (item && item.label && item.value) {
                            if (!me.title_value_map) me.title_value_map = {};
                            me.title_value_map[item.label] = item.value;
                            me.title_value_map[item.value] = item.value;
                            if (me.df && me.df.options) {
                                frappe.utils.add_link_title(me.df.options, item.value, item.label);
                            }
                        }
                    }
                });
            }
        };

        let orig_parse_validate = frappe.ui.form.ControlLink.prototype.parse_validate_and_set_in_model;
        frappe.ui.form.ControlLink.prototype.parse_validate_and_set_in_model = function (value, e, label) {
            if (label && value) {
                if (!this.title_value_map) this.title_value_map = {};
                this.title_value_map[label] = value;
                this.title_value_map[value] = value;
                if (this.df && this.df.options) {
                    frappe.utils.add_link_title(this.df.options, value, label);
                }
            }
            return orig_parse_validate.apply(this, arguments);
        };

        let orig_get_input_value = frappe.ui.form.ControlLink.prototype.get_input_value;
        frappe.ui.form.ControlLink.prototype.get_input_value = function () {
            let val = orig_get_input_value ? orig_get_input_value.apply(this, arguments) : (this.$input ? this.$input.val() : null);
            if (this.df && this.df.options === "Batch" && val) {
                if (this.title_value_map && this.title_value_map[val]) {
                    return this.title_value_map[val];
                }
                if (frappe._link_titles) {
                    let prefix = "Batch::";
                    for (let k in frappe._link_titles) {
                        if (k.startsWith(prefix) && String(frappe._link_titles[k]).trim().toLowerCase() === String(val).trim().toLowerCase()) {
                            return k.substring(prefix.length);
                        }
                    }
                }
            }
            return val;
        };
    }

    $(document).on("mousedown", ".awesomplete li, .awesomplete [role='option']", function (e) {
        let input = $(this).closest(".awesomplete").find("input");
        if (input.length) {
            let me = input.data("control_link");
            if (me) {
                me.selected = true;
            }
        }
    });
})();

function normalize_return_row_quantities(frm) {
    if (!frm || !frm.doc || cint(frm.doc.is_return) !== 1 || frm.doc.docstatus !== 0) return;
    let changed = false;
    const items = frm.doc.items || [];
    if (frm.is_new() && frm.doc.return_against && items.some(it => flt(it.qty) < 0)) {
        const filtered = items.filter(it => flt(it.qty) !== 0 || flt(it.custom_free_qty || 0) !== 0);
        if (filtered.length !== items.length) {
            filtered.forEach((it, idx) => { it.idx = idx + 1; });
            frm.doc.items = filtered;
            changed = true;
        }
    }
    (frm.doc.items || []).forEach(item => {
        if (flt(item.custom_free_qty) > 0) {
            item.custom_free_qty = -Math.abs(flt(item.custom_free_qty));
            changed = true;
        }
        if (item.custom_billed_qty !== undefined && flt(item.custom_billed_qty) > 0) {
            item.custom_billed_qty = flt(item.qty) < 0 ? -Math.abs(flt(item.qty)) : -Math.abs(flt(item.custom_billed_qty));
            changed = true;
        }
    });
    if (changed && frm.refresh_field) {
        frm.refresh_field('items');
    }
}

function recalculate_doc_total_qty(frm) {
    if (!frm || !frm.doc) return;
    const is_ret = cint(frm.doc.is_return) === 1;
    let total = 0.0;
    (frm.doc.items || []).forEach(item => {
        let free_q = flt(item.custom_free_qty || 0);
        if (is_ret && free_q > 0) {
            free_q = -Math.abs(free_q);
        }
        total += (flt(item.qty) + free_q);
    });
    let prec = (frm.fields_dict && frm.fields_dict.total_qty && frm.fields_dict.total_qty.df) ? frm.fields_dict.total_qty.df.precision : 2;
    total = flt(total, prec || 2);
    if (flt(frm.doc.total_qty) !== total) {
        frm.doc.total_qty = total;
        if (frm.fields_dict && frm.fields_dict.total_qty) {
            frm.set_value('total_qty', total);
            frm.refresh_field('total_qty');
        }
    }
}

const sales_parent_handlers = {
    refresh: function (frm) {
        $(document.body).addClass("custom-wide-items-form full-width");
        normalize_return_row_quantities(frm);
        recalculate_doc_total_qty(frm);

        (frm.doc.items || []).forEach(r => {
            if (r.item_code && !r.__previous_item_code) {
                r.__previous_item_code = r.item_code;
            }
        });

        if (frm.cscript && frm.cscript.calculate_taxes_and_totals && !frm.cscript.calculate_taxes_and_totals.__spa_total_qty_patched) {
            const orig_calc = frm.cscript.calculate_taxes_and_totals;
            frm.cscript.calculate_taxes_and_totals = function () {
                const res = orig_calc.apply(this, arguments);
                recalculate_doc_total_qty(frm);
                return res;
            };
            frm.cscript.calculate_taxes_and_totals.__spa_total_qty_patched = true;
        }

        // Ensure manual ewaybill field is always editable
        if (frm.fields_dict.ewaybill) {
            frm.set_df_property('ewaybill', 'read_only', 0);
            frm.set_df_property('ewaybill', 'hidden', 0);
            frm.set_df_property('ewaybill', 'reqd', 0);
        }

        // Ensure doctor, patient, goodwill message, and remarks fields are editable even after submit
        frm.set_df_property('custom_doctor_name', 'read_only', 0);
        frm.set_df_property('custom_patient_name', 'read_only', 0);
        frm.set_df_property('custom_goodwill_message', 'read_only', 0);
        frm.set_df_property('remarks', 'read_only', 0);

        // Position standard inbuilt remarks right below Goodwill Message on main screen
        setTimeout(() => {
            if (frm.fields_dict.remarks && frm.fields_dict.custom_goodwill_message && frm.fields_dict.custom_goodwill_message.$wrapper) {
                frm.fields_dict.remarks.$wrapper.insertAfter(frm.fields_dict.custom_goodwill_message.$wrapper);
                frm.set_df_property('remarks', 'hidden', 0);
                frm.fields_dict.remarks.$wrapper.show();
            } else if (frm.fields_dict.remarks && frm.fields_dict.custom_patient_name && frm.fields_dict.custom_patient_name.$wrapper) {
                frm.fields_dict.remarks.$wrapper.insertAfter(frm.fields_dict.custom_patient_name.$wrapper);
                frm.set_df_property('remarks', 'hidden', 0);
                frm.fields_dict.remarks.$wrapper.show();
            }

            frm.set_df_property('custom_doctor_name', 'read_only', 0);
            frm.set_df_property('custom_patient_name', 'read_only', 0);
            frm.set_df_property('custom_goodwill_message', 'read_only', 0);
            frm.set_df_property('remarks', 'read_only', 0);
        }, 100);

        // Clear default 'No Remarks' on new invoices so user sees a clean empty input
        if (frm.is_new() && frm.doc.remarks === 'No Remarks') {
            frm.set_value('remarks', '');
        }

        // Add button to sort items table alphabetically by Item Name / Item Code
        if (frm.doc.docstatus === 0) {
            frm.add_custom_button(__('Sort Items A-Z'), function () {
                sort_items_alphabetically(frm);
            }, __('Actions'));

            frm.add_custom_button(__('Refresh Customer Addresses'), function () {
                if (!frm.doc.customer) {
                    frappe.msgprint(__('Please select a customer first.'));
                    return;
                }
                frappe.call({
                    method: 'erpnext.accounts.party.get_party_details',
                    args: {
                        party: frm.doc.customer,
                        party_type: 'Customer',
                        doctype: frm.doc.doctype,
                        company: frm.doc.company
                    },
                    callback: function (r) {
                        if (r.message) {
                            if (r.message.customer_address) {
                                frm.set_value('customer_address', r.message.customer_address);
                                frm.set_value('address_display', r.message.address_display);
                            }
                            if (r.message.shipping_address_name) {
                                frm.set_value('shipping_address_name', r.message.shipping_address_name);
                                frm.set_value('shipping_address', r.message.shipping_address);
                            }
                            frappe.show_alert({
                                message: __('Customer Bill To & Ship To addresses updated from master'),
                                indicator: 'green'
                            });
                        }
                    }
                });
            }, __('Actions'));

            if (frm.fields_dict.items && frm.fields_dict.items.grid) {
                frm.fields_dict.items.grid.add_custom_button(__('Sort Items A-Z'), function () {
                    sort_items_alphabetically(frm);
                }, 'top');
            }
        }

        if (frm.doc.doctype === 'Sales Invoice') {
            const has_linked_dn = (frm.doc.items || []).some(r => r.delivery_note);
            if (has_linked_dn) {
                if (frm.doc.docstatus === 0) {
                    frm.add_custom_button(__('DN Settlement Preview'), function () {
                        show_dn_settlement_dialog(frm);
                    }, __('Delivery Settlement'));
                }

                if (frm.doc.docstatus === 1) {
                    if (frm.doc.custom_auto_return_notes) {
                        frm.add_custom_button(__('View Return Notes'), function () {
                            let notes = [];
                            try { notes = JSON.parse(frm.doc.custom_auto_return_notes); } catch (e) { notes = [frm.doc.custom_auto_return_notes]; }
                            if (notes.length === 1) {
                                frappe.set_route('Form', 'Delivery Note', notes[0]);
                            } else {
                                frappe.set_route('List', 'Delivery Note', { name: ['in', notes] });
                            }
                        }, __('Delivery Settlement'));
                    }
                    if (frm.doc.custom_auto_delivery_notes) {
                        frm.add_custom_button(__('View Extra Delivery Notes'), function () {
                            let notes = [];
                            try { notes = JSON.parse(frm.doc.custom_auto_delivery_notes); } catch (e) { notes = [frm.doc.custom_auto_delivery_notes]; }
                            if (notes.length === 1) {
                                frappe.set_route('Form', 'Delivery Note', notes[0]);
                            } else {
                                frappe.set_route('List', 'Delivery Note', { name: ['in', notes] });
                            }
                        }, __('Delivery Settlement'));
                    }
                }
            }
        }

        if (frm.fields_dict.transporter_name) {
            frm.set_df_property('transporter_name', 'read_only', 0);
        }
    },
    onload_post_render: function (frm) {
        $(document.body).addClass("custom-wide-items-form full-width");
        if (frm.fields_dict.remarks && frm.fields_dict.custom_goodwill_message && frm.fields_dict.custom_goodwill_message.$wrapper) {
            frm.fields_dict.remarks.$wrapper.insertAfter(frm.fields_dict.custom_goodwill_message.$wrapper);
            frm.set_df_property('remarks', 'hidden', 0);
            frm.fields_dict.remarks.$wrapper.show();
        }

        frm.set_df_property('custom_doctor_name', 'read_only', 0);
        frm.set_df_property('custom_patient_name', 'read_only', 0);
        frm.set_df_property('custom_goodwill_message', 'read_only', 0);
        frm.set_df_property('remarks', 'read_only', 0);
        if (frm.fields_dict.transporter_name) {
            frm.set_df_property('transporter_name', 'read_only', 0);
        }
        normalize_return_row_quantities(frm);
        recalculate_doc_total_qty(frm);
    },
    is_return: function (frm) {
        normalize_return_row_quantities(frm);
        recalculate_doc_total_qty(frm);
    },
    ewaybill: function (frm) {
        if (frm.fields_dict.transporter_name) {
            frm.set_df_property('transporter_name', 'read_only', 0);
        }
    },
    validate: function (frm) {
        recalculate_doc_total_qty(frm);
    },
    items_add: function (frm) {
        recalculate_doc_total_qty(frm);
    },
    items_remove: function (frm) {
        recalculate_doc_total_qty(frm);
    }
};

frappe.ui.form.on('Sales Invoice', sales_parent_handlers);
frappe.ui.form.on('Delivery Note', sales_parent_handlers);

function sort_items_alphabetically(frm) {
    if (!frm.doc.items || frm.doc.items.length <= 1) {
        frappe.show_alert({
            message: __('Need at least 2 items to sort.'),
            indicator: 'orange'
        }, 3);
        return;
    }

    // Sort items alphabetically by item_name (fallback to item_code)
    frm.doc.items.sort((a, b) => {
        let nameA = (a.item_name || a.item_code || '').trim().toLowerCase();
        let nameB = (b.item_name || b.item_code || '').trim().toLowerCase();
        return nameA.localeCompare(nameB, undefined, { numeric: true, sensitivity: 'base' });
    });

    // Re-index rows (idx is 1-based in Frappe)
    frm.doc.items.forEach((row, idx) => {
        row.idx = idx + 1;
    });

    // Refresh grid display & mark dirty
    frm.refresh_field('items');
    frm.dirty();

    frappe.show_alert({
        message: __('Items sorted alphabetically (A-Z)'),
        indicator: 'green'
    }, 3);
}

function show_dn_settlement_dialog(frm) {
    frappe.call({
        method: 'sales_pricing_assistant.delivery_note_settlement.get_dn_settlement_preview',
        args: {
            doc: frm.doc
        },
        freeze: true,
        freeze_message: __('Calculating Delivery Note settlement...'),
        callback: function (r) {
            if (!r.message || !r.message.has_linked_dn) {
                frappe.msgprint(__('No items are linked to a Delivery Note.'));
                return;
            }
            const data = r.message;
            let rows_html = '';
            (data.items_summary || []).forEach(it => {
                let badge_color = it.return_qty > 0 ? (it.billed_qty > 0 ? 'orange' : 'red') : 'green';
                rows_html += `
                    <tr>
                        <td><b>${it.item_code}</b><br><small class="text-muted">${it.item_name || ''}</small></td>
                        <td>${it.batch_no || '-'}</td>
                        <td>${it.warehouse || '-'}</td>
                        <td class="text-right">${it.delivered_qty}</td>
                        <td class="text-right"><b>${it.billed_qty}</b></td>
                        <td class="text-right text-danger"><b>${it.return_qty > 0 ? it.return_qty : 0}</b></td>
                        <td><span class="indicator-pill ${badge_color}">${it.status}</span></td>
                    </tr>
                `;
            });

            let extra_html = '';
            if (data.extra_items && data.extra_items.length > 0) {
                let extra_rows = '';
                data.extra_items.forEach(it => {
                    extra_rows += `
                        <tr>
                            <td><b>${it.item_code}</b><br><small class="text-muted">${it.item_name || ''}</small></td>
                            <td>${it.batch_no || '-'}</td>
                            <td>${it.warehouse || '-'}</td>
                            <td class="text-right text-primary"><b>+${it.qty}</b></td>
                            <td class="text-right">${format_currency(it.rate)}</td>
                        </tr>
                    `;
                });
                extra_html = `
                    <div style="margin-top: 15px;">
                        <h6 style="font-weight: bold; margin-bottom: 8px;">Extra Items (Will be Delivered on Submit)</h6>
                        <table class="table table-bordered table-sm" style="margin-bottom: 0;">
                            <thead>
                                <tr style="background: var(--bg-light-gray);">
                                    <th>Item</th>
                                    <th>Batch</th>
                                    <th>Warehouse</th>
                                    <th class="text-right">Extra Qty</th>
                                    <th class="text-right">Rate</th>
                                </tr>
                            </thead>
                            <tbody>${extra_rows}</tbody>
                        </table>
                    </div>
                `;
            }

            const html = `
                <div>
                    <div style="display: flex; gap: 10px; margin-bottom: 15px;">
                        <div style="flex: 1; padding: 10px; background: var(--bg-light-gray); border-radius: 6px; text-align: center;">
                            <div style="font-size: 11px; color: var(--text-muted); text-transform: uppercase;">Total Sent (DN)</div>
                            <div style="font-size: 18px; font-weight: bold;">${data.total_delivered}</div>
                        </div>
                        <div style="flex: 1; padding: 10px; background: #e8f5e9; border-radius: 6px; text-align: center;">
                            <div style="font-size: 11px; color: #2e7d32; text-transform: uppercase;">Kept / Billed</div>
                            <div style="font-size: 18px; font-weight: bold; color: #1b5e20;">${data.total_billed}</div>
                        </div>
                        <div style="flex: 1; padding: 10px; background: #fff3e0; border-radius: 6px; text-align: center;">
                            <div style="font-size: 11px; color: #e65100; text-transform: uppercase;">Returning to Stock</div>
                            <div style="font-size: 18px; font-weight: bold; color: #bf360c;">${data.total_returning}</div>
                        </div>
                        <div style="flex: 1; padding: 10px; background: #e3f2fd; border-radius: 6px; text-align: center;">
                            <div style="font-size: 11px; color: #1565c0; text-transform: uppercase;">Extra Delivered</div>
                            <div style="font-size: 18px; font-weight: bold; color: #0d47a1;">${data.total_extra}</div>
                        </div>
                    </div>

                    <div style="max-height: 280px; overflow-y: auto;">
                        <table class="table table-bordered table-sm" style="margin-bottom: 0;">
                            <thead>
                                <tr style="background: var(--bg-light-gray);">
                                    <th>Item</th>
                                    <th>Batch</th>
                                    <th>Warehouse</th>
                                    <th class="text-right">Sent</th>
                                    <th class="text-right">Billed</th>
                                    <th class="text-right">Returning</th>
                                    <th>Status</th>
                                </tr>
                            </thead>
                            <tbody>${rows_html}</tbody>
                        </table>
                    </div>

                    ${extra_html}

                    <div class="alert alert-info" style="margin-top: 15px; margin-bottom: 0; font-size: 12px;">
                        <i class="fa fa-info-circle"></i>
                        <b>Automatic on Submit:</b> ${data.is_return
                            ? `A Return Delivery Note will be automatically created and submitted for the <b>${data.total_returning}</b> returned item(s) to restore inventory.`
                            : `A Return Delivery Note will be automatically created and submitted for the <b>${data.total_returning}</b> returned item(s) to restore inventory, and an Extra Delivery Note will be created for <b>${data.total_extra}</b> extra item(s).`
                        }
                    </div>
                </div>
            `;

            let d = new frappe.ui.Dialog({
                title: __('Delivery Note Settlement Preview'),
                size: 'large',
                fields: [
                    {
                        fieldtype: 'HTML',
                        fieldname: 'preview_html',
                        options: html
                    }
                ],
                primary_action_label: __('Close'),
                primary_action: function () {
                    d.hide();
                }
            });
            d.show();
        }
    });
}



// Duplicate Item Alert with Keyboard Shortcuts (Y / Shift+Y to continue, N / Shift+N / Esc to stop)
function check_duplicate_item(frm, cdt, cdn) {
    let row = locals[cdt]?.[cdn];
    if (!row || !row.item_code || row.is_free_item) return;
    if (frm.doc.doctype !== "Sales Invoice" && frm.doc.doctype !== "Delivery Note") return;
    if (row.__checking_duplicate || window.__spa_active_duplicate_dialog) return;

    // If item_code hasn't changed from previous verified value, do nothing
    if (row.__previous_item_code && row.__previous_item_code === row.item_code) {
        return;
    }

    // Find all other rows with the same item_code (excluding this row and free items)
    let existing_rows = (frm.doc.items || []).filter(r =>
        r.item_code &&
        r.item_code === row.item_code &&
        !r.is_free_item &&
        r !== row &&
        (r.name ? r.name !== row.name : true)
    );

    if (!existing_rows || existing_rows.length === 0) {
        // Not a duplicate; remember this item_code
        row.__previous_item_code = row.item_code;
        return;
    }

    // It is a duplicate!
    row.__checking_duplicate = true;
    window.__spa_active_duplicate_dialog = true;

    // Collect info for the prompt
    let item_code = row.item_code;
    let item_name = row.item_name || existing_rows[0].item_name || item_code;
    let item_display = (item_name && item_name !== item_code) ? `${item_code} — ${item_name}` : item_code;

    let row_nums = existing_rows.map(r => r.idx || ((frm.doc.items || []).indexOf(r) + 1)).filter(Boolean);
    let row_str = row_nums.length > 1 ? `Rows #${row_nums.join(', #')}` : `Row #${row_nums[0]}`;

    // Remove focus from any active grid input so typing doesn't enter into cell
    if (document.activeElement && document.activeElement.blur) {
        document.activeElement.blur();
    }

    let resolved = false;

    function cleanup_listener() {
        window.removeEventListener('keydown', handle_dialog_keydown, true);
        window.__spa_active_duplicate_dialog = false;
        if (locals[cdt]?.[cdn]) {
            locals[cdt][cdn].__checking_duplicate = false;
        }
    }

    function on_continue() {
        if (resolved) return;
        resolved = true;
        cleanup_listener();
        dialog.hide();

        if (locals[cdt]?.[cdn]) {
            locals[cdt][cdn].__previous_item_code = item_code;
        }

        frappe.show_alert({
            message: __('Continuing with duplicate item: {0}', [item_code]),
            indicator: 'blue'
        }, 3);
    }

    function on_stop() {
        if (resolved) return;
        resolved = true;
        cleanup_listener();
        dialog.hide();

        frappe.show_alert({
            message: __('Stopped adding duplicate item: {0}', [item_code]),
            indicator: 'orange'
        }, 3);

        let cur_row = locals[cdt]?.[cdn];
        if (!cur_row) return;

        if (cur_row.__previous_item_code && cur_row.__previous_item_code !== item_code) {
            // Revert back to previous valid item_code
            frappe.model.set_value(cdt, cdn, 'item_code', cur_row.__previous_item_code);
        } else {
            // Newly added row: remove it from grid
            cur_row.item_code = '';
            cur_row.__spa_duplicate_cancelled = true;
            try {
                let grid = frm.fields_dict.items && frm.fields_dict.items.grid;
                let grid_row = grid && grid.grid_rows_by_docname && grid.grid_rows_by_docname[cdn];
                if (grid_row) {
                    grid_row.remove();
                } else {
                    frappe.model.clear_doc(cdt, cdn);
                    frm.refresh_field('items');
                }
            } catch (e) {
                frappe.model.set_value(cdt, cdn, 'item_code', '');
                frm.refresh_field('items');
            }
        }
    }

    function handle_dialog_keydown(e) {
        if (resolved) return;
        let is_y = (e.key === 'y' || e.key === 'Y' || e.code === 'KeyY');
        let is_n = (e.key === 'n' || e.key === 'N' || e.code === 'KeyN' || e.key === 'Escape');

        if (is_y) {
            e.preventDefault();
            e.stopPropagation();
            e.stopImmediatePropagation();
            on_continue();
        } else if (is_n) {
            e.preventDefault();
            e.stopPropagation();
            e.stopImmediatePropagation();
            on_stop();
        }
    }

    window.addEventListener('keydown', handle_dialog_keydown, true);

    let html_content = `
        <div style="padding: 10px 4px;">
            <div style="display: flex; align-items: flex-start; gap: 14px;">
                <div style="font-size: 32px; line-height: 1; color: #f59e0b; flex-shrink: 0;">
                    <i class="fa fa-exclamation-triangle"></i>
                </div>
                <div>
                    <div style="font-size: 15px; font-weight: 600; color: #1e293b; margin-bottom: 6px;">
                        ${__('Item Already Added in Invoice')}
                    </div>
                    <div style="font-size: 13.5px; color: #334155; line-height: 1.5;">
                        <b>${frappe.utils.escape_html(item_display)}</b> is already present in <b>${row_str}</b>.
                    </div>
                    <div style="font-size: 13px; color: #64748b; margin-top: 8px;">
                        ${__('Do you want to continue adding this item again or stop?')}
                    </div>
                </div>
            </div>
            <div style="margin-top: 18px; padding: 10px 14px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; font-size: 12px; color: #475569; display: flex; justify-content: space-between; align-items: center;">
                <span>Press <kbd style="padding: 2px 7px; background: #e2e8f0; border: 1px solid #cbd5e1; border-radius: 4px; font-weight: 700; color: #0f172a;">Y</kbd> or <kbd style="padding: 2px 7px; background: #e2e8f0; border: 1px solid #cbd5e1; border-radius: 4px; font-weight: 700; color: #0f172a;">Shift+Y</kbd> to Continue</span>
                <span>Press <kbd style="padding: 2px 7px; background: #e2e8f0; border: 1px solid #cbd5e1; border-radius: 4px; font-weight: 700; color: #0f172a;">N</kbd> or <kbd style="padding: 2px 7px; background: #e2e8f0; border: 1px solid #cbd5e1; border-radius: 4px; font-weight: 700; color: #0f172a;">Shift+N</kbd> or <kbd style="padding: 2px 7px; background: #e2e8f0; border: 1px solid #cbd5e1; border-radius: 4px; font-weight: 700; color: #0f172a;">Esc</kbd> to Stop</span>
            </div>
        </div>
    `;

    let dialog = new frappe.ui.Dialog({
        title: __('Duplicate Item Alert'),
        fields: [
            {
                fieldtype: 'HTML',
                fieldname: 'body_html',
                options: html_content
            }
        ],
        primary_action_label: __('Continue (Y)'),
        primary_action: on_continue,
        secondary_action_label: __('Stop (N)'),
        secondary_action: on_stop
    });

    dialog.onhide = function () {
        if (!resolved) {
            on_stop();
        }
    };

    dialog.show();

    // Style buttons prominently and focus the Continue button
    setTimeout(() => {
        if (dialog.$wrapper) {
            let primary_btn = dialog.get_primary_btn();
            let secondary_btn = dialog.get_secondary_btn();
            if (primary_btn && primary_btn.length) {
                primary_btn.css({
                    'background-color': '#2563eb',
                    'border-color': '#1d4ed8',
                    'font-weight': '600'
                });
                primary_btn.focus();
            }
            if (secondary_btn && secondary_btn.length) {
                secondary_btn.addClass('btn-danger').removeClass('btn-default').css({
                    'font-weight': '600'
                });
            }
        }
    }, 50);
}

// Track when the user focuses/blurs a row's rate input so direct rate edits are still
// recognized after Tab/blur moves document.activeElement to the next field.
if (!window.__spa_rate_focus_bound) {
    window.__spa_rate_focus_bound = true;
    $(document)
        .on('focusin.spa_rate', '.frappe-control[data-fieldname="rate"] input', function () {
            const $row = $(this).closest('.grid-row');
            const cdn = $row.attr('data-name');
            if (cdn) {
                clearTimeout(window.__spa_editing_rate_timer);
                window.__spa_editing_rate_cdn = cdn;
            }
        })
        .on('focusout.spa_rate', '.frappe-control[data-fieldname="rate"] input', function () {
            clearTimeout(window.__spa_editing_rate_timer);
            window.__spa_editing_rate_timer = setTimeout(() => {
                window.__spa_editing_rate_cdn = null;
            }, 300);
        });
}

const sales_item_handlers = {
    item_code: function (frm, cdt, cdn) {
        let row = locals[cdt]?.[cdn];
        if (row) {
            clearTimeout(row.__spa_debounce_timer);
            row.__spa_item_changing = true;
            clearTimeout(row.__spa_item_changing_timer);
            row.__spa_item_changing_timer = setTimeout(() => {
                if (locals[cdt]?.[cdn]) {
                    locals[cdt][cdn].__spa_item_changing = false;
                }
            }, 800);
        }
        check_duplicate_item(frm, cdt, cdn);
    },

    batch_no: function (frm, cdt, cdn) {
        let row = locals[cdt]?.[cdn];
        if (!row || !row.item_code || !row.batch_no || flt(row.qty) <= 0 || row.is_free_item || frm.doc.is_return) return;
        if (row.__spa_applying || window.__spa_active_dialog || row.__spa_item_changing) return;

        clearTimeout(row.__spa_debounce_timer);
        row.__spa_debounce_timer = setTimeout(() => {
            if (row.__spa_applying || window.__spa_active_dialog || !row.batch_no || flt(row.qty) <= 0 || row.__spa_item_changing) return;
            trigger_pricing_assistant(frm, cdt, cdn);
        }, 350);
    },

    custom_free_qty: function (frm, cdt, cdn) {
        let row = locals[cdt]?.[cdn];
        if (row && cint(frm.doc.is_return) === 1 && flt(row.custom_free_qty) > 0) {
            frappe.model.set_value(cdt, cdn, 'custom_free_qty', -Math.abs(flt(row.custom_free_qty)));
        }
        recalculate_doc_total_qty(frm);
    },

    qty: function (frm, cdt, cdn) {
        let row = locals[cdt][cdn];
        setTimeout(() => {
            recalculate_doc_total_qty(frm);
        }, 50);

        if (!row || !row.item_code || row.is_free_item || frm.doc.is_return) return;

        if (row.__custom_rate_applied && flt(row.discount_percentage) === 0 && flt(row.discount_amount) === 0) {
            let custom_rate = flt(row.__custom_rate_applied);
            // Protect custom price from being overwritten by ERPNext's async apply_price_list
            setTimeout(() => {
                if (flt(row.rate) !== custom_rate && !row.__spa_applying && !row.__spa_discount_changing && flt(row.discount_percentage) === 0 && flt(row.discount_amount) === 0) {
                    frappe.model.set_value(cdt, cdn, 'rate', custom_rate);
                    frappe.model.set_value(cdt, cdn, 'price_list_rate', custom_rate);
                    frappe.model.set_value(cdt, cdn, 'discount_percentage', 0);
                }
            }, 400);
        }

        if (flt(row.qty) <= 0) {
            clearTimeout(row.__spa_debounce_timer);
            return;
        }

        if (row.__spa_applying || window.__spa_active_dialog) return;

        // If item_code was recently changed, check whether this qty change is user-typed vs ERPNext auto-setting default qty = 1
        if (row.__spa_item_changing) {
            let is_user_typing_qty = document.activeElement && $(document.activeElement).closest('[data-fieldname="qty"]').length > 0;
            if (!is_user_typing_qty) {
                // Ignore programmatic qty default from ERPNext get_item_details
                return;
            }
            // User explicitly typed in qty field
            row.__spa_item_changing = false;
        }

        // Trigger pricing assistant after quantity is entered on a batch-assigned row
        if (row.batch_no && flt(row.qty) > 0) {
            clearTimeout(row.__spa_debounce_timer);
            row.__spa_debounce_timer = setTimeout(() => {
                if (row.__spa_applying || window.__spa_active_dialog || !row.batch_no || flt(row.qty) <= 0 || row.__spa_item_changing) return;
                trigger_pricing_assistant(frm, cdt, cdn);
            }, 350);
        }
    },

    price_list_rate: function (frm, cdt, cdn) {
        let row = locals[cdt]?.[cdn];
        if (!row || row.__spa_applying) return;
        row.__spa_discount_changing = true;
        setTimeout(() => {
            let cur = locals[cdt]?.[cdn];
            if (cur) {
                cur.__spa_discount_changing = false;
                if (flt(cur.discount_percentage) === 0 && flt(cur.discount_amount) === 0) {
                    cur.__custom_rate_applied = flt(cur.rate);
                }
            }
        }, 500);
    },

    discount_percentage: function (frm, cdt, cdn) {
        let row = locals[cdt]?.[cdn];
        if (!row || row.__spa_applying) return;
        row.__spa_discount_changing = true;
        setTimeout(() => { row.__spa_discount_changing = false; }, 500);
    },

    discount_amount: function (frm, cdt, cdn) {
        let row = locals[cdt]?.[cdn];
        if (!row || row.__spa_applying) return;
        row.__spa_discount_changing = true;
        setTimeout(() => { row.__spa_discount_changing = false; }, 500);
    },

    rate: function (frm, cdt, cdn) {
        let row = locals[cdt][cdn];
        if (row && flt(row.rate) > 0 && !row.is_free_item && !row.__spa_applying) {
            let new_rate = flt(row.rate);
            // Keep tracked rate in sync
            row.__custom_rate_applied = new_rate;

            // Only reset price_list_rate and discount when the user directly edited the rate field
            // (tracked via focusin/focusout since activeElement has already moved on Tab/blur).
            let active_el = document.activeElement;
            let is_user_editing_rate =
                window.__spa_editing_rate_cdn === cdn ||
                (active_el && $(active_el).closest('[data-fieldname="rate"]').length > 0);
            if (is_user_editing_rate && !row.__spa_discount_changing) {
                if (
                    flt(row.price_list_rate) !== new_rate ||
                    flt(row.discount_percentage) !== 0 ||
                    flt(row.discount_amount) !== 0 ||
                    flt(row.margin_rate_or_amount) !== 0
                ) {
                    row.__spa_applying = true;
                    try {
                        if (flt(row.margin_rate_or_amount) !== 0 || row.margin_type) {
                            frappe.model.set_value(cdt, cdn, 'margin_type', '');
                            frappe.model.set_value(cdt, cdn, 'margin_rate_or_amount', 0);
                        }
                        if (flt(row.discount_percentage) !== 0) {
                            frappe.model.set_value(cdt, cdn, 'discount_percentage', 0);
                        }
                        if (flt(row.discount_amount) !== 0) {
                            frappe.model.set_value(cdt, cdn, 'discount_amount', 0);
                        }
                        frappe.model.set_value(cdt, cdn, 'price_list_rate', new_rate);
                        if (flt(row.rate) !== new_rate) {
                            frappe.model.set_value(cdt, cdn, 'rate', new_rate);
                        }
                    } finally {
                        setTimeout(() => { row.__spa_applying = false; }, 100);
                    }
                }
            }
        }
    },

    serial_no: function (frm, cdt, cdn) {
        let row = locals[cdt]?.[cdn];
        if (!row || !row.serial_no) return;

        let this_serial = (row.serial_no || '').trim();
        if (!this_serial) return;

        // Check if this serial is already used in any other row
        let duplicate_row = (frm.doc.items || []).find(r =>
            r.name !== cdn &&
            r.serial_no &&
            r.serial_no.trim() === this_serial
        );

        if (duplicate_row) {
            let row_num = duplicate_row.idx || ((frm.doc.items || []).indexOf(duplicate_row) + 1);
            frappe.show_alert({
                message: __('Serial No <b>{0}</b> is already used in Row #{1}. Please select a different serial number.', [this_serial, row_num]),
                indicator: 'red'
            }, 5);
            // Clear the duplicate
            frappe.model.set_value(cdt, cdn, 'serial_no', '');
        }
    },

    form_render: function (frm, cdt, cdn) {
        let row = locals[cdt]?.[cdn];
        if (!row) return;

        // Set get_query on serial_no to exclude serials already used in other rows
        // AND keep the standard ERPNext filters (status=Active, item_code)
        if (frm.fields_dict.items && frm.fields_dict.items.grid) {
            let grid_row = frm.fields_dict.items.grid.open_grid_row;
            if (grid_row && grid_row.fields_dict && grid_row.fields_dict.serial_no) {
                grid_row.fields_dict.serial_no.get_query = function () {
                    let cur_row = locals[cdt]?.[cdn];
                    let filters = [
                        ['Serial No', 'status', 'in', cint(frm.doc.is_return) === 1 ? ['Delivered', 'Active', ''] : ['Active', '']],
                    ];
                    if (cur_row && cur_row.item_code) {
                        filters.push(['Serial No', 'item_code', '=', cur_row.item_code]);
                    }
                    // Exclude serials already chosen in other rows of this document
                    let used_serials = (frm.doc.items || [])
                        .filter(r => r.name !== cdn && r.serial_no)
                        .map(r => r.serial_no.trim())
                        .filter(Boolean);
                    if (used_serials.length > 0) {
                        filters.push(['Serial No', 'name', 'not in', used_serials]);
                    }
                    return { filters };
                };
            }
        }

        if (frm.fields_dict.items && frm.fields_dict.items.grid && frm.fields_dict.items.grid.open_grid_row) {
            let grid_row = frm.fields_dict.items.grid.open_grid_row;
            if (grid_row) {
                let existing_btn = grid_row.wrapper.find('.spa-open-pricing-btn');
                if (cint(frm.doc.is_return) === 1) {
                    existing_btn.hide();
                } else {
                    if (!grid_row.__spa_btn_added) {
                        grid_row.__spa_btn_added = true;
                        let btn = $(`<button class="btn btn-xs btn-default spa-open-pricing-btn" style="margin-top: 6px; margin-bottom: 6px;">
                            <i class="fa fa-tag text-primary"></i> ${__('Sales Pricing Assistant')}
                        </button>`);
                        btn.on('click', function (e) {
                            e.preventDefault();
                            let cur_row = locals[cdt]?.[cdn];
                            if (!cur_row || !cur_row.batch_no) {
                                frappe.msgprint(__('Please select a Batch Number first.'));
                                return;
                            }
                            if (flt(cur_row.qty) <= 0) {
                                frappe.msgprint(__('Please enter a Quantity greater than 0 first.'));
                                return;
                            }
                            trigger_pricing_assistant(frm, cdt, cdn);
                        });
                        grid_row.wrapper.find('.grid-row-header').append(btn);
                    } else {
                        existing_btn.show();
                    }
                }
            }
        }
    }
};

frappe.ui.form.on('Sales Invoice Item', sales_item_handlers);
frappe.ui.form.on('Delivery Note Item', sales_item_handlers);

function trigger_pricing_assistant(frm, cdt, cdn) {
    let row = locals[cdt][cdn];
    if (!row || !row.item_code || !row.batch_no || flt(row.qty) <= 0 || row.is_free_item || row.__spa_applying || window.__spa_active_dialog || row.__spa_item_changing) return;

    if (!frm.doc.customer) {
        frappe.show_alert({
            message: __('Please select a Customer first to see historical pricing and margins.'),
            indicator: 'orange'
        }, 4);
        return;
    }

    let req_qty = flt(row.qty) || 1.0;

    // Call backend API
    frappe.call({
        method: 'sales_pricing_assistant.api.get_pricing_details',
        args: {
            customer: frm.doc.customer,
            item_code: row.item_code,
            batch_no: row.batch_no,
            company: frm.doc.company || null,
            warehouse: row.warehouse || null,
            exclude_invoice: (frm.doc && !frm.doc.__islocal) ? frm.doc.name : null
        },
        freeze: false,
        callback: function (r) {
            if (r.message) {
                if (window.__spa_active_dialog) return;

                let data = r.message;
                let batches = data.batches || [];
                let current_batch = batches.find(b => b.name === row.batch_no || b.batch_id === row.batch_no || b.custom_batch_id_all === row.batch_no);
                let available_qty = current_batch ? flt(current_batch.batch_qty) : (data.batch_qty != null ? flt(data.batch_qty) : 0);
                let clean_batch_name = current_batch?.custom_batch_id_all || current_batch?.batch_id || data.custom_batch_id_all || row.batch_no;

                // Verify if the required quantities are present in the batch
                if (req_qty > available_qty) {
                    frappe.msgprint({
                        title: __('Insufficient Batch Quantity'),
                        indicator: 'red',
                        message: __('Batch <b>{0}</b> only has <b>{1} {2}</b> available in stock, but requested quantity is <b>{3}</b>.', [
                            frappe.utils.escape_html(clean_batch_name),
                            available_qty,
                            frappe.utils.escape_html(data.stock_uom || 'Nos'),
                            req_qty
                        ])
                    });
                    return;
                }

                show_pricing_dialog(frm, cdt, cdn, data);
            }
        }
    });
}

function show_pricing_dialog(frm, cdt, cdn, data) {
    let row = locals[cdt][cdn];
    if (!row) return;

    window.__spa_active_dialog = true;
    let currency = frm.doc.currency || '₹';
    let batches = data.batches || [];

    // Determine active batch
    let current_batch = null;
    let active_batch_key = row.batch_no || row.custom_batch_id_all || data.batch_no;
    if (active_batch_key && batches.length > 0) {
        let key_lower = String(active_batch_key).trim().toLowerCase();
        current_batch = batches.find(b =>
            (b.name && String(b.name).trim().toLowerCase() === key_lower) ||
            (b.batch_id && String(b.batch_id).trim().toLowerCase() === key_lower) ||
            (b.custom_batch_id_all && String(b.custom_batch_id_all).trim().toLowerCase() === key_lower)
        );
    }
    if (!current_batch && batches.length > 0) {
        current_batch = batches.find(b => !b.is_expired && b.batch_qty > 0) || batches[0];
    }

    let row_disc_pct = flt(row.discount_percentage) || 0;
    let row_disc_amt = flt(row.discount_amount) || 0;
    let has_initial_discount = (row_disc_pct > 0 || row_disc_amt > 0);
    let current_rate = flt(row.rate) || 0.0;
    if (has_initial_discount) {
        let rwm = flt(row.rate_with_margin) || 0.0;
        let plr = flt(row.price_list_rate) || 0.0;
        if (rwm > 0) {
            current_rate = rwm;
        } else if (plr > 0) {
            current_rate = plr;
        }
    } else if (!current_rate) {
        current_rate = flt(data.standard_rate) || 0.0;
    }

    function get_field_precision(fieldname, fallback) {
        if (typeof precision === 'function') {
            let p = precision(fieldname, row);
            if (p !== undefined && p !== null && !isNaN(p)) return p;
        }
        return fallback;
    }
    let rate_prec = get_field_precision('rate', 2);
    let disc_amt_prec = get_field_precision('discount_amount', 2);
    let disc_pct_prec = get_field_precision('discount_percentage', 2);

    let active_disc_mode = 'none';
    let initial_disc_pct = 0;
    let initial_disc_amt = 0;
    if (row_disc_pct > 0) {
        active_disc_mode = 'pct';
        initial_disc_pct = flt(row_disc_pct, disc_pct_prec);
        initial_disc_amt = current_rate > 0
            ? flt((current_rate * initial_disc_pct) / 100, disc_amt_prec)
            : 0;
    } else if (row_disc_amt > 0) {
        active_disc_mode = 'amt';
        initial_disc_amt = flt(row_disc_amt, disc_amt_prec);
        initial_disc_pct = 0;
    }

    let min_price = current_batch ? flt(current_batch.minimum_selling_price) : (flt(data.minimum_selling_price) || 0.0);
    let purchase_rate = current_batch ? flt(current_batch.purchase_rate) : (flt(data.purchase_rate) || 0.0);
    let landed_price = (current_batch && flt(current_batch.landed_price) > 0)
        ? flt(current_batch.landed_price)
        : (flt(data.landed_price) > 0 ? flt(data.landed_price) : (purchase_rate > 0 ? purchase_rate : 0.0));
    let landed_subtitle = (current_batch?.landed_subtitle || data.landed_subtitle || ((landed_price > 0 && landed_price === purchase_rate) ? 'Net landed cost' : ''));
    let purchase_voucher = current_batch ? (current_batch.purchase_voucher || '') : (data.purchase_voucher || '');
    let mrp = current_batch ? flt(current_batch.mrp) : (flt(data.mrp) || 0.0);

    // Initial Free and Billed Quantities from row (Single-Row Column Pattern)
    let initial_free_qty = flt(row.custom_free_qty) || 0;
    let is_free_initially_checked = initial_free_qty > 0;
    let current_qty = flt(row.custom_billed_qty) || flt(row.qty) || 1.0;
    if (current_qty <= 0) current_qty = 1.0;

    // Helper: Get available serials for a specific batch
    function get_serials_for_batch(batch_name) {
        if (!data.has_serial_no && (!data.serial_records || data.serial_records.length === 0)) {
            return [];
        }
        let records = data.serial_records || [];
        if (batches && batches.length > 0) {
            if (!batch_name) return [];
            let b_key = String(batch_name).trim().toLowerCase();
            let b = batches.find(x =>
                (x.name && String(x.name).trim().toLowerCase() === b_key) ||
                (x.batch_id && String(x.batch_id).trim().toLowerCase() === b_key) ||
                (x.custom_batch_id_all && String(x.custom_batch_id_all).trim().toLowerCase() === b_key)
            );
            let b_name = b ? String(b.name).trim().toLowerCase() : b_key;
            let b_clean = b && b.custom_batch_id_all ? String(b.custom_batch_id_all).trim().toLowerCase() : (b && b.batch_id ? String(b.batch_id).trim().toLowerCase() : '');
            return records.filter(s => {
                if (!s.batch_no) return false;
                let sn_batch = String(s.batch_no).trim().toLowerCase();
                return (sn_batch === b_name || (b_clean && sn_batch === b_clean));
            }).map(s => s.serial_no || s.name);
        } else {
            // Non-batched item with serial numbers
            return records.map(s => s.serial_no || s.name);
        }
    }

    // Serial numbers
    let all_serial_records = data.serial_records || [];
    let has_serial_tracking = Boolean(data.has_serial_no || all_serial_records.length > 0);
    let initial_batch_key = current_batch ? current_batch.name : (data.batch_no || row.batch_no || (batches[0]?.name));
    let valid_initial_serials = new Set(get_serials_for_batch(initial_batch_key));
    let has_initial_serials = valid_initial_serials.size > 0;
    let initial_selected_serials = [];
    if (row.serial_no) {
        initial_selected_serials = (row.serial_no || '').split(/[\n,]/).map(s => s.trim()).filter(s => valid_initial_serials.has(s));
    }
    // Auto-select serial numbers by default if available and not already set
    if (initial_selected_serials.length === 0 && has_initial_serials) {
        let initial_batch_serials = get_serials_for_batch(initial_batch_key);
        let target_qty = Math.round(current_qty) || 1;
        for (let i = 0; i < Math.min(target_qty, initial_batch_serials.length); i++) {
            initial_selected_serials.push(initial_batch_serials[i]);
        }
    }
    if (initial_selected_serials.length > 0) {
        current_qty = initial_selected_serials.length;
    }

    // Default price calculation
    let default_price = current_rate;
    if (!default_price || default_price === 0) {
        let base_for_default = (purchase_rate > 0) ? purchase_rate : landed_price;
        if (base_for_default > 0) {
            default_price = Math.round(base_for_default * 1.1 * 100) / 100;
        } else if (mrp > 0) {
            default_price = mrp;
        }
    }

    // Build batch dropdown options
    let batch_options = [];
    if (batches.length > 0) {
        batches.forEach(b => {
            let label = `${b.custom_batch_id_all || b.batch_id} — MRP: ${currency} ${format_currency(b.mrp, currency)} | Stock: ${b.batch_qty} ${data.stock_uom}${b.expiry_formatted ? ' | Exp: ' + b.expiry_formatted : ''}${b.is_expired ? ' (EXPIRED)' : ''}`;
            batch_options.push({
                label: label,
                value: b.name
            });
        });
    }

    let fields = [];

    // Batch Selector Dropdown (if batch tracking or batches exist)
    if (batches.length > 0) {
        fields.push({
            fieldname: 'section_batch_select',
            fieldtype: 'Section Break',
            label: __('Batch Selection')
        });
        fields.push({
            fieldname: 'selected_batch_no',
            label: __('Select Batch (Available in Stock)'),
            fieldtype: 'Select',
            options: batch_options,
            default: current_batch ? current_batch.name : (batch_options[0]?.value || ''),
            reqd: 1
        });
    }

    // Serial Number Section
    if (has_serial_tracking) {
        fields.push({
            fieldname: 'section_serial_select',
            fieldtype: 'Section Break',
            label: __('Serial Number Selection'),
            hidden: !has_initial_serials
        });
        fields.push({
            fieldname: 'serial_selection_html',
            fieldtype: 'HTML',
            hidden: !has_initial_serials
        });
    }

    fields.push(
        {
            fieldname: 'info_html',
            fieldtype: 'HTML'
        },
        {
            fieldname: 'section_history',
            fieldtype: 'Section Break',
            label: __('Last 5 Occasions Prices (Customer: {0})', [frm.doc.customer])
        },
        {
            fieldname: 'history_html',
            fieldtype: 'HTML'
        },
        {
            fieldname: 'section_purchase_history',
            fieldtype: 'Section Break',
            label: __('Last 5 Purchase Invoices'),
            collapsible: 1
        },
        {
            fieldname: 'purchase_history_html',
            fieldtype: 'HTML'
        },
        {
            fieldname: 'section_strategy',
            fieldtype: 'Section Break',
            label: __('Pricing Calculation & Options')
        },
        {
            fieldname: 'margin_type',
            label: __('Margin Type'),
            fieldtype: 'Select',
            options: ['Percentage (%)', 'Flat Amount (' + currency + ')'],
            default: 'Percentage (%)'
        },
        {
            fieldname: 'margin_base',
            label: __('Margin Base Rate'),
            fieldtype: 'Select',
            options: [
                { label: __('Purchase Price (Nominal rate)'), value: 'Purchase Price' },
                { label: __('Avg Landed Price (Net after discount)'), value: 'Avg Landed Price' }
            ],
            default: 'Purchase Price'
        },
        {
            fieldname: 'margin_value',
            label: __('Margin Value'),
            fieldtype: 'Float',
            description: __('Enter margin to calculate price from Landed Price or Purchase Rate')
        },
        {
            fieldname: 'col_break_1',
            fieldtype: 'Column Break'
        },
        {
            fieldname: 'quantity',
            label: __('Billed Quantity ({0})', [data.stock_uom || 'Nos']),
            fieldtype: 'Float',
            default: current_qty,
            reqd: 1
        },
        {
            fieldname: 'final_price',
            label: __('Final Selling Price ({0})', [currency]),
            fieldtype: 'Currency',
            default: default_price,
            reqd: 1,
            description: min_price > 0 ? __('Minimum Selling Price floor: {0} {1}', [currency, format_currency(min_price, currency)]) : ''
        },
        {
            fieldname: 'override_min_price',
            label: __('Override Minimum Selling Price'),
            fieldtype: 'Check',
            default: 0,
            description: __('Check this box to permit setting price lower than Minimum Selling Price')
        },
        {
            fieldname: 'section_discount',
            fieldtype: 'Section Break',
            label: __('Discount Options')
        },
        {
            fieldname: 'discount_percentage',
            label: __('Discount (%)'),
            fieldtype: 'Float',
            default: initial_disc_pct,
            description: __('Percentage discount on Selling Price')
        },
        {
            fieldname: 'col_break_disc_1',
            fieldtype: 'Column Break'
        },
        {
            fieldname: 'discount_amount',
            label: __('Discount Amount ({0})', [currency]),
            fieldtype: 'Currency',
            default: initial_disc_amt,
            description: __('Flat discount per unit')
        },
        {
            fieldname: 'col_break_disc_2',
            fieldtype: 'Column Break'
        },
        {
            fieldname: 'net_rate_html',
            fieldtype: 'HTML'
        },
        {
            fieldname: 'section_free_scheme',
            fieldtype: 'Section Break',
            label: __('Free Item / Scheme / Replacement (Single-Row Column Pattern)')
        },
        {
            fieldname: 'add_free_item',
            label: __('Add Free Item (Recorded in dedicated Free Qty column)'),
            fieldtype: 'Check',
            default: is_free_initially_checked ? 1 : 0
        },
        {
            fieldname: 'free_quantity',
            label: __('Free Quantity ({0})', [data.stock_uom || 'Nos']),
            fieldtype: 'Float',
            default: initial_free_qty || 1.0,
            depends_on: 'eval:doc.add_free_item == 1'
        },
        {
            fieldname: 'free_scheme_summary_html',
            fieldtype: 'HTML'
        },
        {
            fieldname: 'validation_msg_html',
            fieldtype: 'HTML'
        }
    );

    // Selected serials tracking state
    let selected_serials_set = new Set(initial_selected_serials);
    let user_cleared_serials = false;

    let dialog = new frappe.ui.Dialog({
        title: __('Pricing Assistant — {0}', [data.item_name || data.item_code]),
        size: 'large',
        fields: fields,
        primary_action_label: __('Apply Price (Enter)'),
        primary_action: function (values) {
            let disc_info = compute_discount_values();
            if (disc_info.error) {
                frappe.msgprint({
                    title: __('Invalid Discount'),
                    indicator: 'red',
                    message: disc_info.error
                });
                return;
            }

            let selected_price = flt(disc_info.base_price, rate_prec);
            let apply_disc_pct = disc_info.disc_pct;
            let apply_disc_amt = disc_info.disc_amt;
            let apply_net_rate = flt(disc_info.net_rate, rate_prec);
            let selected_qty = flt(dialog.get_value('quantity')) || 1.0;
            let is_free_checked = Boolean(dialog.get_value('add_free_item'));
            let free_qty = is_free_checked ? flt(dialog.get_value('free_quantity')) : 0;
            let is_override = Boolean(
                dialog.get_value('override_min_price') ||
                dialog.fields_dict.override_min_price.$input.is(':checked')
            );

            if (min_price > 0 && apply_net_rate < min_price && !is_override) {
                let msg = apply_disc_amt > 0
                    ? __('The net rate after discount ({0} {1}) is below the Minimum Selling Price ({0} {2}).<br><br>Please check <strong>"Override Minimum Selling Price"</strong> to authorize this price.', [currency, format_currency(apply_net_rate, currency), format_currency(min_price, currency)])
                    : __('The selected price ({0} {1}) is below the Minimum Selling Price ({0} {2}).<br><br>Please check <strong>"Override Minimum Selling Price"</strong> to authorize this price.', [currency, format_currency(apply_net_rate, currency), format_currency(min_price, currency)]);
                frappe.msgprint({
                    title: __('Price Below Minimum'),
                    indicator: 'red',
                    message: msg
                });
                return;
            }

            if (is_free_checked && free_qty <= 0) {
                frappe.msgprint(__('Please specify a valid Free Quantity greater than 0.'));
                return;
            }

            let chosen_batch_name = dialog.fields_dict.selected_batch_no ? dialog.get_value('selected_batch_no') : (current_batch?.name || data.batch_no || row.batch_no);
            let b = (batches || []).find(item => item.name === chosen_batch_name) || current_batch;
            let chosen_clean_batch = b ? (b.custom_batch_id_all || b.batch_id) : (data.custom_batch_id_all || data.batch_id || chosen_batch_name);

            let total_req_qty = selected_qty + (is_free_checked ? free_qty : 0);
            let batch_avail = b ? flt(b.batch_qty) : (data.batch_qty != null ? flt(data.batch_qty) : 0);
            if (b && total_req_qty > batch_avail) {
                frappe.msgprint({
                    title: __('Insufficient Batch Quantity'),
                    indicator: 'red',
                    message: __('Batch <b>{0}</b> only has <b>{1} {2}</b> available in stock, but total requested quantity is <b>{3}</b> (Billed: {4}, Free: {5}).', [
                        frappe.utils.escape_html(chosen_clean_batch),
                        batch_avail,
                        frappe.utils.escape_html(data.stock_uom || 'Nos'),
                        total_req_qty,
                        selected_qty,
                        free_qty
                    ])
                });
                return;
            }

            let selected_serials = Array.from(selected_serials_set);

            // Filter selected serials to ensure they strictly belong to the chosen batch
            let valid_batch_serials = new Set(get_serials_for_batch(chosen_batch_name));
            selected_serials = selected_serials.filter(sn => valid_batch_serials.has(sn));

            // Mark applying state so programmatic child row updates do not trigger dialog recursively
            row.__spa_applying = true;
            row.__custom_rate_applied = apply_net_rate;

            function apply_pricing_to_row(target_cdt, target_cdn) {
                let target_row = locals[target_cdt]?.[target_cdn];
                if (!target_row) return;
                if (target_row.margin_type || flt(target_row.margin_rate_or_amount) !== 0) {
                    frappe.model.set_value(target_cdt, target_cdn, 'margin_type', '');
                    frappe.model.set_value(target_cdt, target_cdn, 'margin_rate_or_amount', 0);
                }
                frappe.model.set_value(target_cdt, target_cdn, 'price_list_rate', selected_price);
                if (apply_disc_pct > 0) {
                    frappe.model.set_value(target_cdt, target_cdn, 'discount_percentage', apply_disc_pct);
                    frappe.model.set_value(target_cdt, target_cdn, 'discount_amount', apply_disc_amt);
                } else {
                    frappe.model.set_value(target_cdt, target_cdn, 'discount_percentage', 0);
                    frappe.model.set_value(target_cdt, target_cdn, 'discount_amount', apply_disc_amt);
                }
                frappe.model.set_value(target_cdt, target_cdn, 'rate', apply_net_rate);
                target_row.__custom_rate_applied = apply_net_rate;
            }

            let disc_alert_suffix = '';
            if (apply_disc_pct > 0) {
                disc_alert_suffix = ` (Disc: ${apply_disc_pct}%, Net: ${currency} ${format_currency(apply_net_rate, currency)})`;
            } else if (apply_disc_amt > 0) {
                disc_alert_suffix = ` (Disc: ${currency} ${format_currency(apply_disc_amt, currency)}, Net: ${currency} ${format_currency(apply_net_rate, currency)})`;
            }

            if (selected_serials.length > 0) {
                // Serialized workflow: Create/populate Y rows with Qty 1 and respective serial_no
                let Y = selected_serials.length;

                // 1. Update 1st Row (the active row in place)
                frappe.model.set_value(cdt, cdn, 'qty', 1);
                if (frappe.meta.has_field(cdt, 'custom_billed_qty')) {
                    frappe.model.set_value(cdt, cdn, 'custom_billed_qty', 1);
                }
                if (frappe.meta.has_field(cdt, 'custom_free_qty')) {
                    frappe.model.set_value(cdt, cdn, 'custom_free_qty', is_free_checked ? free_qty : 0);
                }
                apply_pricing_to_row(cdt, cdn);

                if (frappe.meta.has_field(cdt, 'serial_no')) {
                    frappe.model.set_value(cdt, cdn, 'serial_no', selected_serials[0]);
                }
                if (frappe.meta.has_field(cdt, 'use_serial_batch_fields')) {
                    frappe.model.set_value(cdt, cdn, 'use_serial_batch_fields', 1);
                }
                if (chosen_batch_name) {
                    frappe.model.set_value(cdt, cdn, 'batch_no', chosen_batch_name);
                }
                if (chosen_clean_batch && frappe.meta.has_field(cdt, 'custom_batch_id_all')) {
                    frappe.model.set_value(cdt, cdn, 'custom_batch_id_all', chosen_clean_batch);
                }
                let chosen_exp = current_batch?.expiry_date || data.batch_expiry || '';
                if (chosen_exp && frappe.meta.has_field(cdt, 'custom_expiry')) {
                    frappe.model.set_value(cdt, cdn, 'custom_expiry', chosen_exp);
                }
                if (mrp > 0 && frappe.meta.has_field(cdt, 'custom_mrp')) {
                    frappe.model.set_value(cdt, cdn, 'custom_mrp', mrp);
                }

                // 2. Add remaining (Y - 1) rows with identical price, discount, batch, mrp, and next serial_no
                for (let i = 1; i < Y; i++) {
                    let sn = selected_serials[i];
                    let new_row = frm.add_child('items', {
                        item_code: row.item_code,
                        item_name: row.item_name || data.item_name,
                        description: row.description || '',
                        uom: row.uom || data.stock_uom,
                        stock_uom: row.stock_uom || data.stock_uom,
                        conversion_factor: row.conversion_factor || 1,
                        qty: 1,
                        custom_billed_qty: 1,
                        custom_free_qty: 0,
                        rate: apply_net_rate,
                        price_list_rate: selected_price,
                        discount_percentage: apply_disc_pct,
                        discount_amount: apply_disc_amt,
                        margin_type: '',
                        margin_rate_or_amount: 0,
                        serial_no: sn,
                        use_serial_batch_fields: 1,
                        batch_no: chosen_batch_name || row.batch_no || '',
                        custom_batch_id_all: chosen_clean_batch || row.custom_batch_id_all || '',
                        custom_expiry: chosen_exp || '',
                        custom_mrp: mrp || row.custom_mrp || 0,
                        warehouse: row.warehouse || '',
                        income_account: row.income_account || '',
                        expense_account: row.expense_account || '',
                        cost_center: row.cost_center || ''
                    });
                    new_row.__custom_rate_applied = apply_net_rate;
                    new_row.__spa_applying = true;
                }

                // 3. Clean up any companion free rows
                let companion_row = (frm.doc.items || []).find(r => r.is_free_item && (r.__spa_parent_cdn === cdn || (r.item_code === data.item_code && r.batch_no === chosen_batch_name)));
                if (companion_row) {
                    frappe.model.clear_doc(companion_row.doctype, companion_row.name);
                    frm.doc.items = (frm.doc.items || []).filter(r => r.name !== companion_row.name);
                }

                if (frm && frm.refresh_field) {
                    frm.refresh_field('items');
                }

                // Re-apply rates across created rows to protect against ERPNext async handlers
                setTimeout(() => {
                    (frm.doc.items || []).forEach(it => {
                        if (it.item_code === row.item_code && it.__spa_applying && it.__custom_rate_applied !== undefined) {
                            apply_pricing_to_row(it.doctype, it.name);
                        }
                    });
                    frm.refresh_field('items');
                }, 300);

                let alert_msg = `Created ${Y} item rows for Serial Nos: ${selected_serials.join(', ')} — Price: ${currency} ${format_currency(selected_price, currency)}${disc_alert_suffix} each`;
                frappe.show_alert({
                    message: __(alert_msg),
                    indicator: 'green'
                }, 4);

            } else {
                // Non-serialized or single quantity workflow
                frappe.model.set_value(cdt, cdn, 'qty', selected_qty);
                if (frappe.meta.has_field(cdt, 'custom_billed_qty')) {
                    frappe.model.set_value(cdt, cdn, 'custom_billed_qty', selected_qty);
                }
                if (frappe.meta.has_field(cdt, 'custom_free_qty')) {
                    frappe.model.set_value(cdt, cdn, 'custom_free_qty', is_free_checked ? free_qty : 0);
                }

                apply_pricing_to_row(cdt, cdn);

                if (chosen_batch_name) {
                    frappe.model.set_value(cdt, cdn, 'batch_no', chosen_batch_name);
                }
                if (chosen_clean_batch && frappe.meta.has_field(cdt, 'custom_batch_id_all')) {
                    frappe.model.set_value(cdt, cdn, 'custom_batch_id_all', chosen_clean_batch);
                }
                let chosen_exp = current_batch?.expiry_date || data.batch_expiry || '';
                if (chosen_exp && frappe.meta.has_field(cdt, 'custom_expiry')) {
                    frappe.model.set_value(cdt, cdn, 'custom_expiry', chosen_exp);
                }
                if (mrp > 0 && frappe.meta.has_field(cdt, 'custom_mrp')) {
                    frappe.model.set_value(cdt, cdn, 'custom_mrp', mrp);
                }

                let companion_row = (frm.doc.items || []).find(r => r.is_free_item && (r.__spa_parent_cdn === cdn || (r.item_code === data.item_code && r.batch_no === chosen_batch_name)));
                if (companion_row) {
                    frappe.model.clear_doc(companion_row.doctype, companion_row.name);
                    frm.doc.items = (frm.doc.items || []).filter(r => r.name !== companion_row.name);
                }

                if (frm && frm.refresh_field) {
                    frm.refresh_field('items');
                }
                recalculate_doc_total_qty(frm);

                setTimeout(() => {
                    apply_pricing_to_row(cdt, cdn);
                    recalculate_doc_total_qty(frm);
                }, 300);

                let alert_text = `Applied Batch ${chosen_clean_batch || chosen_batch_name || ''} — Price: ${currency} ${format_currency(selected_price, currency)}${disc_alert_suffix} (Billed: ${selected_qty})`;
                if (is_free_checked && free_qty > 0) {
                    alert_text += ` + ${free_qty} Free`;
                }

                frappe.show_alert({
                    message: __(alert_text),
                    indicator: 'green'
                }, 3);
            }

            window.__spa_active_dialog = false;
            dialog.hide();
            setTimeout(() => {
                row.__spa_applying = false;
                (frm.doc.items || []).forEach(it => {
                    it.__spa_applying = false;
                });
            }, 600);

            // Keyboard Navigation: Focus current row's rate column
            setTimeout(() => {
                let grid = frm.fields_dict.items?.grid;
                if (grid && row) {
                    let grid_row = grid.grid_rows_by_docname[row.name];
                    if (grid_row) {
                        if (typeof grid_row.toggle_editable_row === 'function') {
                            grid_row.toggle_editable_row(true);
                        }
                        let $row_wrapper = grid.wrapper.find(`.grid-row[data-name="${row.name}"]`);
                        if ($row_wrapper.length) {
                            let $target = $row_wrapper.find('input[data-fieldname="rate"], input[data-fieldname="custom_mrp"]').first();
                            if (!$target.length) {
                                $target = $row_wrapper.find('input:visible:enabled').last();
                            }
                            if ($target.length) {
                                $target.focus().select();
                            }
                        }
                    }
                }
            }, 120);
        },
        secondary_action_label: __('Cancel / Ignore (Esc)'),
        secondary_action: function () {
            window.__spa_active_dialog = false;
            if (row) {
                row.__spa_applying = false;
            }
            dialog.hide();
        }
    });

    dialog.on_hide = function () {
        window.__spa_active_dialog = false;
        if (row) {
            setTimeout(() => {
                row.__spa_applying = false;
            }, 300);
        }
    };

    // Serial Number Selector Renderer
    function render_serial_selector() {
        if (!dialog.fields_dict.serial_selection_html) return;

        let $wrapper = dialog.fields_dict.serial_selection_html.$wrapper;
        let batch_field_val = dialog.fields_dict.selected_batch_no ? dialog.get_value('selected_batch_no') : null;
        let chosen_batch = (batch_field_val && String(batch_field_val).trim())
            || current_batch?.name
            || data.batch_no
            || row.batch_no
            || (batches[0]?.name)
            || '';
        let serials_list = get_serials_for_batch(chosen_batch);

        // Filter selected_serials_set so that any serials from another batch are cleared
        let valid_serials_set = new Set(serials_list);
        for (let sn of Array.from(selected_serials_set)) {
            if (!valid_serials_set.has(sn)) {
                selected_serials_set.delete(sn);
            }
        }

        // If this batch has NO serial numbers, hide the serial selection section entirely
        if (serials_list.length === 0) {
            $wrapper.empty();
            if (dialog.fields_dict.section_serial_select) {
                dialog.set_df_property('section_serial_select', 'hidden', 1);
            }
            dialog.set_df_property('serial_selection_html', 'hidden', 1);
            return;
        }

        // If this batch HAS serial numbers, ensure section is visible
        if (dialog.fields_dict.section_serial_select) {
            dialog.set_df_property('section_serial_select', 'hidden', 0);
        }
        dialog.set_df_property('serial_selection_html', 'hidden', 0);

        // Auto-select serial numbers by default if none selected and user has not manually cleared them
        if (!user_cleared_serials && selected_serials_set.size === 0 && serials_list.length > 0) {
            let target_qty = Math.round(flt(dialog.get_value('quantity'))) || 1;
            for (let i = 0; i < Math.min(target_qty, serials_list.length); i++) {
                selected_serials_set.add(serials_list[i]);
            }
            if (selected_serials_set.size > 0 && dialog.fields_dict.quantity) {
                dialog.set_value('quantity', selected_serials_set.size);
            }
        }

        let current_target_qty = flt(dialog.get_value('quantity')) || 1.0;
        let selected_count = selected_serials_set.size;
        let b = (batches || []).find(x => x.name === chosen_batch || x.batch_id === chosen_batch || x.custom_batch_id_all === chosen_batch) || current_batch;
        let clean_batch_display = b ? (b.custom_batch_id_all || b.batch_id || b.name) : chosen_batch;

        let chips_html = serials_list.map(sn => {
            let is_selected = selected_serials_set.has(sn);
            return `
                <div class="spa-serial-chip ${is_selected ? 'selected' : ''}" data-serial="${frappe.utils.escape_html(sn)}" style="
                    display: inline-flex;
                    align-items: center;
                    gap: 6px;
                    padding: 6px 12px;
                    border-radius: 20px;
                    font-size: 12px;
                    font-weight: 600;
                    cursor: pointer;
                    user-select: none;
                    transition: all 0.15s ease-in-out;
                    border: 1.5px solid ${is_selected ? '#0284c7' : '#cbd5e1'};
                    background: ${is_selected ? '#e0f2fe' : '#ffffff'};
                    color: ${is_selected ? '#0369a1' : '#475569'};
                    box-shadow: ${is_selected ? '0 1px 3px rgba(2,132,199,0.2)' : 'none'};
                ">
                    <span style="font-size: 13px; font-weight: bold;">${is_selected ? '✓' : '+'}</span>
                    <span>${frappe.utils.escape_html(sn)}</span>
                </div>
            `;
        }).join('');

        let html = `
            <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; margin-bottom: 12px;">
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; flex-wrap: wrap; gap: 8px;">
                    <div style="display: flex; align-items: center; gap: 8px;">
                        <span style="font-size: 12px; font-weight: 700; color: #334155;">Available Serials for Batch ${frappe.utils.escape_html(clean_batch_display)} (${serials_list.length})</span>
                        <span class="badge" style="background: ${selected_count > 0 ? '#0284c7' : '#94a3b8'}; color: #fff; font-size: 11px; padding: 3px 8px; border-radius: 12px;">
                            Selected: ${selected_count}
                        </span>
                    </div>
                    <div style="display: flex; gap: 6px; align-items: center;">
                        <input type="text" class="form-control input-xs spa-serial-search" placeholder="Filter serials..." style="width: 140px; height: 26px; font-size: 11px; border-radius: 4px;">
                        <button type="button" class="btn btn-xs btn-default btn-autoselect-serials" style="font-size: 11px; height: 26px;">
                            <i class="fa fa-check-circle text-primary"></i> Auto-select First ${current_target_qty > 0 ? Math.round(current_target_qty) : 1}
                        </button>
                        <button type="button" class="btn btn-xs btn-default btn-clear-serials" style="font-size: 11px; height: 26px;">
                            Clear
                        </button>
                    </div>
                </div>

                <div class="spa-serials-container" style="display: flex; flex-wrap: wrap; gap: 8px; max-height: 140px; overflow-y: auto; padding: 4px 0;">
                    ${chips_html}
                </div>

                <div style="margin-top: 8px; font-size: 11px; color: ${selected_count > 0 ? '#059669' : '#64748b'}; font-weight: 500;">
                    ${selected_count > 0 ? `✓ ${selected_count} serial number(s) selected. Applying will create ${selected_count} row(s) in invoice with Qty 1 each.` : 'ℹ️ Click serial numbers to select. Selecting Y serials will automatically set quantity to Y and create Y invoice rows.'}
                </div>
            </div>
        `;
        $wrapper.html(html);

        // Bind Chip Clicks
        $wrapper.find('.spa-serial-chip').on('click', function (e) {
            e.preventDefault();
            let sn = $(this).data('serial');
            if (selected_serials_set.has(sn)) {
                selected_serials_set.delete(sn);
                if (selected_serials_set.size === 0) {
                    user_cleared_serials = true;
                }
            } else {
                selected_serials_set.add(sn);
                user_cleared_serials = false;
            }
            if (selected_serials_set.size > 0) {
                dialog.set_value('quantity', selected_serials_set.size);
            }
            render_serial_selector();
            update_validation_status();
        });

        // Bind Search Input
        $wrapper.find('.spa-serial-search').on('input', function () {
            let q = $(this).val().toLowerCase().trim();
            $wrapper.find('.spa-serial-chip').each(function () {
                let sn = String($(this).data('serial')).toLowerCase();
                $(this).toggle(sn.includes(q));
            });
        });

        // Bind Auto-select
        $wrapper.find('.btn-autoselect-serials').on('click', function (e) {
            e.preventDefault();
            user_cleared_serials = false;
            let target_qty = Math.round(flt(dialog.get_value('quantity'))) || 1;
            selected_serials_set.clear();
            let visible_chips = $wrapper.find('.spa-serial-chip:visible');
            for (let i = 0; i < Math.min(target_qty, visible_chips.length); i++) {
                selected_serials_set.add($(visible_chips[i]).data('serial'));
            }
            dialog.set_value('quantity', selected_serials_set.size || target_qty);
            render_serial_selector();
            update_validation_status();
        });

        // Bind Clear
        $wrapper.find('.btn-clear-serials').on('click', function (e) {
            e.preventDefault();
            user_cleared_serials = true;
            selected_serials_set.clear();
            render_serial_selector();
            update_validation_status();
        });
    }

    // Dynamic Metric Summary Cards Updater
    function update_metric_cards() {
        let clean_batch_display = current_batch ? (current_batch.custom_batch_id_all || current_batch.batch_id || current_batch.name) : (data.custom_batch_id_all || data.batch_id || data.batch_no || 'None');
        let batch_exp = current_batch ? (current_batch.expiry_formatted || current_batch.expiry_date) : data.batch_expiry;
        let batch_stock = current_batch ? `${current_batch.batch_qty} ${data.stock_uom || 'Nos'}` : '';

        let metric_cards_html = `
            <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(130px, 1fr)); gap: 12px; margin-bottom: 12px;">
                <div style="background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 14px; text-align: center;">
                    <div style="font-size: 11px; font-weight: 600; text-transform: uppercase; color: #64748b; letter-spacing: 0.5px;">Selected Batch</div>
                    <div style="font-size: 16px; font-weight: 700; color: #1e293b; margin-top: 4px;">${frappe.utils.escape_html(clean_batch_display)}</div>
                    ${batch_exp ? `<div style="font-size: 11px; color: #64748b; margin-top: 2px;">Exp: ${frappe.utils.escape_html(batch_exp)}</div>` : ''}
                    ${batch_stock ? `<div style="font-size: 11px; color: #0284c7; font-weight: 600; margin-top: 2px;">Avail Stock: ${frappe.utils.escape_html(batch_stock)}</div>` : ''}
                </div>

                <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 8px; padding: 10px 14px; text-align: center;">
                    <div style="font-size: 11px; font-weight: 600; text-transform: uppercase; color: #166534; letter-spacing: 0.5px;">Batch MRP</div>
                    <div style="font-size: 16px; font-weight: 700; color: #15803d; margin-top: 4px;">${currency} ${format_currency(mrp, currency)}</div>
                </div>

                <div style="background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; padding: 10px 14px; text-align: center;">
                    <div style="font-size: 11px; font-weight: 600; text-transform: uppercase; color: #1e40af; letter-spacing: 0.5px;">Purchase Price</div>
                    <div style="font-size: 16px; font-weight: 700; color: #2563eb; margin-top: 4px;">${currency} ${format_currency(purchase_rate, currency)}</div>
                    ${purchase_voucher ? `<div style="font-size: 10px; color: #3b82f6; margin-top: 2px;">${frappe.utils.escape_html(purchase_voucher)}</div>` : ''}
                </div>

                <div style="background: #faf5ff; border: 1px solid #e9d5ff; border-radius: 8px; padding: 10px 14px; text-align: center;">
                    <div style="font-size: 11px; font-weight: 600; text-transform: uppercase; color: #6d28d9; letter-spacing: 0.5px;">Avg Landed Price</div>
                    <div style="font-size: 16px; font-weight: 700; color: #7c3aed; margin-top: 4px;">${currency} ${format_currency((landed_price > 0 ? landed_price : purchase_rate), currency)}</div>
                    ${landed_subtitle ? `<div style="font-size: 10px; color: #8b5cf6; margin-top: 2px;">${frappe.utils.escape_html(landed_subtitle)}</div>` : ''}
                </div>

                <div style="background: #fff7ed; border: 1px solid #fed7aa; border-radius: 8px; padding: 10px 14px; text-align: center;">
                    <div style="font-size: 11px; font-weight: 600; text-transform: uppercase; color: #9a3412; letter-spacing: 0.5px;">Min Selling Price</div>
                    <div style="font-size: 16px; font-weight: 700; color: #ea580c; margin-top: 4px;">${currency} ${format_currency(min_price, currency)}</div>
                </div>
            </div>
        `;
        dialog.fields_dict.info_html.$wrapper.html(metric_cards_html);
    }

    update_metric_cards();

    // History Table
    let history_table_html = '';
    if (data.history && data.history.length > 0) {
        history_table_html = `
            <div style="border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; margin-bottom: 12px;">
                <table class="table table-bordered table-hover" style="margin-bottom: 0; font-size: 12px;">
                    <thead style="background: #f8fafc;">
                        <tr>
                            <th style="padding: 8px 10px; width: 40px;">#</th>
                            <th style="padding: 8px 10px;">Invoice No</th>
                            <th style="padding: 8px 10px;">Batch</th>
                            <th style="padding: 8px 10px; text-align: right;">Qty</th>
                            <th style="padding: 8px 10px; text-align: right;">MRP</th>
                            <th style="padding: 8px 10px; text-align: right;">Price List Rate</th>
                            <th style="padding: 8px 10px; text-align: center;">Disc.</th>
                            <th style="padding: 8px 10px; text-align: right;">After Disc.</th>
                            <th style="padding: 8px 10px; text-align: center; width: 95px;">Action</th>
                        </tr>
                    </thead>
                    <tbody>
        `;

        data.history.forEach((h, index) => {
            let hist_batch_clean = h.custom_batch_id_all || h.batch_no || '-';
            let hist_mrp = flt(h.mrp || h.custom_mrp || 0);
            let hist_mrp_display = hist_mrp > 0 ? `${currency} ${format_currency(hist_mrp, currency)}` : '-';
            let hist_orig_price = flt(h.original_rate || h.rate || 0);
            let hist_net_price = flt(h.rate || 0);
            let hist_disc_pct = Math.abs(flt(h.discount_percentage || 0));
            let hist_disc_amt = Math.abs(flt(h.discount_amount || 0));
            let hist_disc_display = '-';
            if (hist_disc_pct > 0) {
                hist_disc_display = `${hist_disc_pct}%`;
            } else if (hist_disc_amt > 0) {
                hist_disc_display = `${currency} ${format_currency(hist_disc_amt, currency)}`;
            }
            history_table_html += `
                <tr>
                    <td style="padding: 7px 10px; font-weight: 600; color: #64748b;">${index + 1}</td>
                    <td style="padding: 7px 10px;"><a href="/app/sales-invoice/${frappe.utils.escape_html(h.voucher_no)}" target="_blank" style="font-weight: 500;">${frappe.utils.escape_html(h.voucher_no)}</a></td>
                    <td style="padding: 7px 10px; color: #475569;">${frappe.utils.escape_html(hist_batch_clean)}</td>
                    <td style="padding: 7px 10px; text-align: right; color: #475569;">${format_number(h.qty)} ${frappe.utils.escape_html(h.uom || '')}</td>
                    <td style="padding: 7px 10px; text-align: right; font-weight: 600; color: #166534;">${hist_mrp_display}</td>
                    <td style="padding: 7px 10px; text-align: right; font-weight: 700; color: #0f172a;">${currency} ${format_currency(hist_orig_price, currency)}</td>
                    <td style="padding: 7px 10px; text-align: center; color: #b45309; font-weight: 600;">${hist_disc_display}</td>
                    <td style="padding: 7px 10px; text-align: right; font-weight: 600; color: #475569;">${currency} ${format_currency(hist_net_price, currency)}</td>
                    <td style="padding: 5px 10px; text-align: center;">
                        <button type="button" class="btn btn-xs btn-primary btn-pick-price" data-price="${hist_orig_price}" style="font-size: 11px; padding: 2px 8px;">
                            Use Price
                        </button>
                    </td>
                </tr>
            `;
        });

        history_table_html += `
                    </tbody>
                </table>
            </div>
        `;
    } else {
        history_table_html = `
            <div style="background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 8px; padding: 14px; text-align: center; color: #64748b; font-size: 13px; margin-bottom: 12px;">
                No prior sales history found for this customer and product.
            </div>
        `;
    }
    dialog.fields_dict.history_html.$wrapper.html(history_table_html);

    // Pick Price Click handler
    dialog.fields_dict.history_html.$wrapper.find('.btn-pick-price').on('click', function (e) {
        e.preventDefault();
        let picked_price = flt($(this).data('price'));
        dialog.set_value('final_price', picked_price);
        sync_discount_on_price_change(picked_price);
    });

    // Last 5 Purchase Invoices Table
    let purchase_history_html = '';
    if (data.purchase_history && data.purchase_history.length > 0) {
        purchase_history_html = `
            <div style="border: 1px solid #e2e8f0; border-radius: 8px; overflow-x: auto; margin-bottom: 12px;">
                <table class="table table-bordered table-hover" style="margin-bottom: 0; font-size: 12px;">
                    <thead style="background: #f8fafc;">
                        <tr>
                            <th style="padding: 8px 10px; width: 36px;">#</th>
                            <th style="padding: 8px 10px;">Invoice No</th>
                            <th style="padding: 8px 10px;">Supplier Inv Date</th>
                            <th style="padding: 8px 10px;">Supplier Inv No</th>
                            <th style="padding: 8px 10px; text-align: right;">Qty</th>
                            <th style="padding: 8px 10px; text-align: right;">Price</th>
                            <th style="padding: 8px 10px;">Batch</th>
                            <th style="padding: 8px 10px;">Serial No</th>
                        </tr>
                    </thead>
                    <tbody>
        `;
        data.purchase_history.forEach((p, index) => {
            let free_q = flt(p.custom_free_qty || 0);
            let qty_text = `${format_number(p.qty)} ${frappe.utils.escape_html(p.uom || '')}${free_q > 0 ? ` <span class="text-muted">(+${format_number(free_q)} Free)</span>` : ''}`;
            let rate_val = flt(p.rate || 0);
            let net_val = flt(p.net_rate || 0);
            let price_html = (net_val > 0 && Math.abs(net_val - rate_val) > 0.01)
                ? `${currency} ${format_currency(rate_val, currency)}<br><small class="text-muted">Net: ${currency} ${format_currency(net_val, currency)}</small>`
                : `${currency} ${format_currency(rate_val, currency)}`;
            purchase_history_html += `
                <tr>
                    <td style="padding: 7px 10px; font-weight: 600; color: #64748b;">${index + 1}</td>
                    <td style="padding: 7px 10px;"><a href="/app/purchase-invoice/${frappe.utils.escape_html(p.voucher_no)}" target="_blank" style="font-weight: 600;">${frappe.utils.escape_html(p.voucher_no)}</a></td>
                    <td style="padding: 7px 10px; color: #475569;">${frappe.utils.escape_html(p.bill_date_formatted || '-')}</td>
                    <td style="padding: 7px 10px; color: #475569;">${frappe.utils.escape_html(p.bill_no || '-')}</td>
                    <td style="padding: 7px 10px; text-align: right; color: #475569;">${qty_text}</td>
                    <td style="padding: 7px 10px; text-align: right; font-weight: 700; color: #0f172a;">${price_html}</td>
                    <td style="padding: 7px 10px; color: #475569;">${frappe.utils.escape_html(p.batch_display || '-')}</td>
                    <td style="padding: 7px 10px; color: #475569; max-width: 160px; word-break: break-word;">${frappe.utils.escape_html(p.serial_display || '-')}</td>
                </tr>
            `;
        });
        purchase_history_html += `
                    </tbody>
                </table>
            </div>
        `;
    } else {
        purchase_history_html = `
            <div style="background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 8px; padding: 14px; text-align: center; color: #64748b; font-size: 13px; margin-bottom: 12px;">
                No prior Purchase Invoices found for this product.
            </div>
        `;
    }
    dialog.fields_dict.purchase_history_html.$wrapper.html(purchase_history_html);

    // Discount helpers (keeps ERPNext invariant: pct mode recomputes amt; amt mode keeps pct=0)
    let is_syncing_discount = false;

    function get_live_numeric(fieldname) {
        let ctrl = dialog.fields_dict[fieldname];
        if (!ctrl) return 0;
        if (ctrl.$input && ctrl.$input.length) {
            let raw = ctrl.$input.val();
            if (raw === undefined || raw === null || String(raw).trim() === '') return 0;
            return typeof ctrl.parse === 'function' ? flt(ctrl.parse(raw)) : flt(raw);
        }
        return flt(dialog.get_value(fieldname));
    }

    function set_dialog_field_silent(fieldname, val) {
        let ctrl = dialog.fields_dict[fieldname];
        if (!ctrl) return;
        is_syncing_discount = true;
        try {
            ctrl.value = val;
            ctrl.set_input(val);
        } finally {
            is_syncing_discount = false;
        }
    }

    function compute_discount_values(price_override) {
        let base_price = (price_override !== undefined && price_override !== null)
            ? flt(price_override)
            : get_live_numeric('final_price');
        let raw_pct = get_live_numeric('discount_percentage');
        let raw_amt = get_live_numeric('discount_amount');

        let disc_pct = 0;
        let disc_amt = 0;
        let error = null;

        if (active_disc_mode === 'pct') {
            if (raw_pct < 0) {
                error = __('Discount (%) cannot be negative.');
            } else if (raw_pct > 100) {
                error = __('Discount (%) cannot exceed 100%.');
            }
            disc_pct = flt(raw_pct, disc_pct_prec);
            if (disc_pct > 0 && base_price > 0) {
                disc_amt = flt((base_price * disc_pct) / 100, disc_amt_prec);
            }
        } else if (active_disc_mode === 'amt') {
            if (raw_amt < 0) {
                error = __('Discount Amount cannot be negative.');
            } else if (raw_amt > base_price) {
                error = __('Discount Amount ({0} {1}) cannot exceed Selling Price ({0} {2}).', [
                    currency,
                    format_currency(raw_amt, currency),
                    format_currency(base_price, currency)
                ]);
            }
            disc_amt = flt(raw_amt, disc_amt_prec);
            disc_pct = 0;
        } else {
            if (raw_pct < 0) error = __('Discount (%) cannot be negative.');
            else if (raw_amt < 0) error = __('Discount Amount cannot be negative.');
        }

        let net_rate = flt(base_price - disc_amt, rate_prec);
        if (net_rate < 0 && !error) net_rate = 0;
        let equiv_pct = (base_price > 0 && disc_amt > 0)
            ? flt((disc_amt / base_price) * 100, 2)
            : 0;

        return {
            base_price,
            disc_pct,
            disc_amt,
            net_rate,
            equiv_pct,
            error
        };
    }

    function sync_discount_on_price_change(price_override) {
        if (active_disc_mode === 'pct') {
            let pct = get_live_numeric('discount_percentage');
            let base_p = (price_override !== undefined && price_override !== null)
                ? flt(price_override)
                : get_live_numeric('final_price');
            let calc_amt = (pct > 0 && base_p > 0) ? flt((base_p * pct) / 100, disc_amt_prec) : 0;
            set_dialog_field_silent('discount_amount', calc_amt);
        }
        update_validation_status(price_override);
    }

    function update_net_rate_preview(disc_info) {
        if (!dialog.fields_dict.net_rate_html) return;
        let $wrapper = dialog.fields_dict.net_rate_html.$wrapper;
        let has_disc = disc_info.disc_amt > 0;
        let sub_text = '';
        if (has_disc) {
            if (disc_info.disc_pct > 0) {
                sub_text = `-${currency} ${format_currency(disc_info.disc_amt, currency)} (${disc_info.disc_pct}%)`;
            } else {
                sub_text = `-${currency} ${format_currency(disc_info.disc_amt, currency)} (~${disc_info.equiv_pct}%)`;
            }
        } else {
            sub_text = __('No discount applied');
        }
        $wrapper.html(`
            <div style="background: ${has_disc ? '#ecfdf5' : '#f8fafc'}; border: 1px solid ${has_disc ? '#6ee7b7' : '#e2e8f0'}; border-radius: 6px; padding: 8px 12px; margin-top: 2px; text-align: center;">
                <div style="font-size: 10px; font-weight: 600; text-transform: uppercase; color: ${has_disc ? '#047857' : '#64748b'}; letter-spacing: 0.4px;">${__('Net Rate (After Disc.)')}</div>
                <div style="font-size: 16px; font-weight: 700; color: ${disc_info.error ? '#b91c1c' : (has_disc ? '#065f46' : '#0f172a')}; margin-top: 2px;">${currency} ${format_currency(disc_info.net_rate, currency)}</div>
                <div style="font-size: 11px; color: ${has_disc ? '#059669' : '#64748b'}; margin-top: 1px;">${sub_text}</div>
            </div>
        `);
    }

    // Calculate Price from Margin
    function calculate_margin_price() {
        let m_type = dialog.get_value('margin_type');
        let m_base = dialog.get_value('margin_base') || 'Purchase Price';
        let m_val_raw = dialog.get_value('margin_value');
        if (m_val_raw === undefined || m_val_raw === null || m_val_raw === '') {
            return;
        }
        let m_val = flt(m_val_raw);
        let base_rate = (m_base === 'Purchase Price') ? purchase_rate : (landed_price > 0 ? landed_price : purchase_rate);
        let calc_price = 0.0;

        if (base_rate > 0) {
            if (m_type.includes('Percentage')) {
                calc_price = base_rate * (1 + (m_val / 100));
            } else {
                calc_price = base_rate + m_val;
            }
            calc_price = Math.round(calc_price * 100) / 100;
            dialog.set_value('final_price', calc_price);
            sync_discount_on_price_change(calc_price);
            return;
        }
        sync_discount_on_price_change();
    }

    // Helper to get apply button reliably
    function get_apply_btn() {
        return dialog.$wrapper.find('.modal-footer button').filter(function () {
            return $(this).text().trim().includes('Apply Price') || $(this).hasClass('btn-primary');
        });
    }

    // Free Scheme Summary Updater (Single-Row Column Pattern)
    function update_free_scheme_summary(disc_info) {
        let is_free_checked = Boolean(dialog.get_value('add_free_item'));
        let $wrapper = dialog.fields_dict.free_scheme_summary_html.$wrapper;
        if (!is_free_checked) {
            $wrapper.html('');
            return;
        }

        let info = disc_info || compute_discount_values();
        let billed_qty = flt(dialog.get_value('quantity')) || 1.0;
        let free_qty = flt(dialog.get_value('free_quantity')) || 0;
        let price = info.net_rate;
        let total_deducted = billed_qty + free_qty;
        let total_billed_amount = flt(billed_qty * price, 2);
        let disc_note = info.disc_amt > 0
            ? ` (after ${info.disc_pct > 0 ? `${info.disc_pct}%` : `${currency} ${format_currency(info.disc_amt, currency)}`} disc.)`
            : '';

        $wrapper.html(`
            <div style="background: #f0fdf4; border: 1px solid #bbf7d0; border-radius: 6px; padding: 8px 12px; margin-top: 10px; font-size: 12px; color: #166534; line-height: 1.4;">
                <strong>Free Scheme Breakdown (Single-Row Column Pattern):</strong><br>
                • Customer Billed: <strong>${billed_qty} ${data.stock_uom || 'Nos'}</strong> @ ${currency} ${format_currency(price, currency)}${disc_note} = <strong>${currency} ${format_currency(total_billed_amount, currency)}</strong><br>
                • Free Quantity Column: <strong>+${free_qty} Free</strong> (Tracked in Free Qty column, standard rate & financials preserved)<br>
                • <strong>Total Warehouse Stock Deducted: ${total_deducted} units</strong>
            </div>
        `);
    }

    // Validation Status Updater
    function update_validation_status(price_override) {
        let disc_info = compute_discount_values(price_override);
        let current_final_price = disc_info.net_rate;
        let is_override = Boolean(
            dialog.get_value('override_min_price') ||
            dialog.fields_dict.override_min_price.$input.is(':checked')
        );
        let $msg_wrapper = dialog.fields_dict.validation_msg_html.$wrapper;
        let $override_field = dialog.fields_dict.override_min_price.$wrapper;
        let $btn = get_apply_btn();

        update_net_rate_preview(disc_info);

        if (disc_info.error) {
            $msg_wrapper.html(`
                <div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 6px; padding: 8px 12px; margin-top: 10px; display: flex; align-items: center; gap: 8px;">
                    <span style="font-size: 15px;">⚠️</span>
                    <div style="font-size: 12px; color: #991b1b; font-weight: 500;">
                        ${frappe.utils.escape_html(disc_info.error)}
                    </div>
                </div>
            `);
            $override_field.hide();
            $btn.prop('disabled', true).css({ 'opacity': '0.5', 'cursor': 'not-allowed' });
        } else if (min_price > 0 && current_final_price < min_price) {
            $override_field.show();
            let rate_label = disc_info.disc_amt > 0 ? __('Net rate after discount') : __('Price');
            if (!is_override) {
                $msg_wrapper.html(`
                    <div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 6px; padding: 8px 12px; margin-top: 10px; display: flex; align-items: center; gap: 8px;">
                        <span style="font-size: 15px;">⚠️</span>
                        <div style="font-size: 12px; color: #991b1b; font-weight: 500;">
                            ${rate_label} (${currency} ${format_currency(current_final_price, currency)}) is below Minimum Selling Price (${currency} ${format_currency(min_price, currency)}). Check <strong>Override Minimum Selling Price</strong> below to apply.
                        </div>
                    </div>
                `);
                $btn.prop('disabled', true).css({ 'opacity': '0.5', 'cursor': 'not-allowed' });
            } else {
                $msg_wrapper.html(`
                    <div style="background: #fffbeb; border: 1px solid #fde68a; border-radius: 6px; padding: 8px 12px; margin-top: 10px; display: flex; align-items: center; gap: 8px;">
                        <span style="font-size: 15px;">ℹ️</span>
                        <div style="font-size: 12px; color: #92400e; font-weight: 500;">
                            Minimum Selling Price override active. Price can now be applied.
                        </div>
                    </div>
                `);
                $btn.prop('disabled', false).css({ 'opacity': '1', 'cursor': 'pointer' });
            }
        } else {
            $msg_wrapper.html('');
            $override_field.hide();
            $btn.prop('disabled', false).css({ 'opacity': '1', 'cursor': 'pointer' });
        }

        update_free_scheme_summary(disc_info);
    }

    // Dynamic Batch Selection change listener
    if (dialog.fields_dict.selected_batch_no) {
        dialog.fields_dict.selected_batch_no.$input.on('change', function () {
            let chosen_name = dialog.get_value('selected_batch_no');
            let b = (batches || []).find(item => item.name === chosen_name);
            if (b) {
                current_batch = b;
                purchase_rate = flt(b.purchase_rate) || flt(data.standard_rate) || 0.0;
                purchase_voucher = b.purchase_voucher || '';
                landed_price = (b && flt(b.landed_price) > 0)
                    ? flt(b.landed_price)
                    : (purchase_rate > 0 ? purchase_rate : (flt(data.landed_price) || 0.0));
                landed_subtitle = b.landed_subtitle || ((landed_price > 0 && landed_price === purchase_rate) ? 'Net landed cost' : '');
                mrp = flt(b.mrp) || 0.0;
                min_price = flt(b.minimum_selling_price) || flt(data.minimum_selling_price) || 0.0;
                user_cleared_serials = false;
                render_serial_selector();
                update_metric_cards();
                calculate_margin_price();
                update_validation_status();
            }
        });
    }

    // Bind inputs
    dialog.fields_dict.margin_type.$input.on('change', calculate_margin_price);
    if (dialog.fields_dict.margin_base) {
        dialog.fields_dict.margin_base.$input.on('change', calculate_margin_price);
    }
    dialog.fields_dict.margin_value.$input.on('input change', calculate_margin_price);
    dialog.fields_dict.final_price.$input.on('input change', function () {
        sync_discount_on_price_change();
    });
    if (dialog.fields_dict.discount_percentage) {
        dialog.fields_dict.discount_percentage.$input.on('input change', function () {
            if (is_syncing_discount) return;
            let pct = get_live_numeric('discount_percentage');
            active_disc_mode = pct > 0 ? 'pct' : 'none';
            let base_p = get_live_numeric('final_price');
            let calc_amt = (pct > 0 && base_p > 0) ? flt((base_p * pct) / 100, disc_amt_prec) : 0;
            set_dialog_field_silent('discount_amount', calc_amt);
            update_validation_status();
        });
    }
    if (dialog.fields_dict.discount_amount) {
        dialog.fields_dict.discount_amount.$input.on('input change', function () {
            if (is_syncing_discount) return;
            let amt = get_live_numeric('discount_amount');
            active_disc_mode = amt > 0 ? 'amt' : 'none';
            set_dialog_field_silent('discount_percentage', 0);
            update_validation_status();
        });
    }
    dialog.fields_dict.quantity.$input.on('input change', function () {
        update_validation_status();
        render_serial_selector();
    });
    dialog.fields_dict.add_free_item.$input.on('change click', update_validation_status);
    dialog.fields_dict.free_quantity.$input.on('input change', update_validation_status);
    dialog.fields_dict.override_min_price.$input.on('change click input', function () {
        setTimeout(update_validation_status, 50);
    });

    // Support keyboard Enter key to submit dialog
    dialog.$wrapper.find('input').on('keydown', function (e) {
        if (e.key === 'Enter') {
            e.preventDefault();
            dialog.get_primary_btn().trigger('click');
        }
    });

    dialog.show();
    if (dialog.fields_dict.margin_base && !dialog.get_value('margin_base')) {
        dialog.set_value('margin_base', 'Purchase Price');
    }
    if (current_batch && dialog.fields_dict.selected_batch_no) {
        dialog.set_value('selected_batch_no', current_batch.name);
    }
    render_serial_selector();
    setTimeout(() => {
        render_serial_selector();
        update_validation_status();
    }, 150);
}
