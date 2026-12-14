frappe.ui.form.on('Item', {
    refresh: function (frm) {
        if (frm.is_new() || !frm.fields_dict.custom_last_5_purchases_html) {
            if (frm.fields_dict.custom_last_5_purchases_html) {
                frm.fields_dict.custom_last_5_purchases_html.$wrapper.html('');
            }
            return;
        }

        const $wrapper = frm.fields_dict.custom_last_5_purchases_html.$wrapper;
        $wrapper.html('<div class="text-muted" style="padding: 8px 0; font-size: 12px;">Loading last 5 purchase invoices...</div>');

        frappe.call({
            method: 'sales_pricing_assistant.api.get_last_5_purchase_invoices',
            args: { item_code: frm.doc.name },
            callback: function (r) {
                const rows = r.message || [];
                const currency = frappe.defaults.get_default('currency') || 'INR';

                if (!rows.length) {
                    $wrapper.html(`
                        <div style="background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 8px; padding: 14px; text-align: center; color: #64748b; font-size: 13px;">
                            No submitted Purchase Invoices found for this item.
                        </div>
                    `);
                    return;
                }

                let body_html = '';
                rows.forEach((p, idx) => {
                    const free_q = flt(p.custom_free_qty || 0);
                    const qty_text = `${format_number(p.qty)} ${frappe.utils.escape_html(p.uom || '')}${free_q > 0 ? ` <span class="text-muted">(+${format_number(free_q)} Free)</span>` : ''}`;
                    const rate_val = flt(p.rate || 0);
                    const net_val = flt(p.net_rate || 0);
                    const price_html = (net_val > 0 && Math.abs(net_val - rate_val) > 0.01)
                        ? `${currency} ${format_currency(rate_val, currency)}<br><small class="text-muted">Net: ${currency} ${format_currency(net_val, currency)}</small>`
                        : `${currency} ${format_currency(rate_val, currency)}`;

                    body_html += `
                        <tr>
                            <td style="padding: 7px 10px; font-weight: 600; color: #64748b;">${idx + 1}</td>
                            <td style="padding: 7px 10px;"><a href="/app/purchase-invoice/${frappe.utils.escape_html(p.voucher_no)}" target="_blank" style="font-weight: 600;">${frappe.utils.escape_html(p.voucher_no)}</a></td>
                            <td style="padding: 7px 10px; color: #475569;">${frappe.utils.escape_html(p.bill_date_formatted || '-')}</td>
                            <td style="padding: 7px 10px; color: #475569;">${frappe.utils.escape_html(p.bill_no || '-')}</td>
                            <td style="padding: 7px 10px; text-align: right; color: #475569;">${qty_text}</td>
                            <td style="padding: 7px 10px; text-align: right; font-weight: 700; color: #0f172a;">${price_html}</td>
                            <td style="padding: 7px 10px; color: #475569;">${frappe.utils.escape_html(p.batch_display || '-')}</td>
                            <td style="padding: 7px 10px; color: #475569; max-width: 180px; word-break: break-word;">${frappe.utils.escape_html(p.serial_display || '-')}</td>
                        </tr>
                    `;
                });

                $wrapper.html(`
                    <div style="border: 1px solid #e2e8f0; border-radius: 8px; overflow-x: auto; margin-top: 4px;">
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
                            <tbody>${body_html}</tbody>
                        </table>
                    </div>
                `);
            }
        });
    }
});
