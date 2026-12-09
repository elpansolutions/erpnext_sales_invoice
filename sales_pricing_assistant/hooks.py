app_name = "sales_pricing_assistant"
app_title = "Sales Pricing Assistant"
app_publisher = "Custom"
app_description = "Sales Invoice Pricing Assistant with Batch-wise Purchase Price, MRP, and Margin Controls"
app_email = "admin@example.com"
app_license = "mit"

# Includes in <head>
# ------------------
app_include_js = "/assets/sales_pricing_assistant/js/sales_invoice_pricing.js?v=20261031_1"
app_include_js = "/assets/sales_pricing_assistant/js/sales_invoice_pricing.js?v=20261125_1"

doctype_js = {
    "Sales Invoice": "public/js/sales_invoice_pricing.js",
    "Delivery Note": "public/js/sales_invoice_pricing.js"
}

fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            ["name", "in", ["Item-minimum_selling_price"]]
        ]
    },
    {
        "dt": "Client Script",
        "filters": [
            ["name", "in", ["test", "delivery_note_qty_guard"]]
        ]
    }
]

after_install = "sales_pricing_assistant.setup_custom_fields.setup_custom_fields"
after_migrate = [
    "sales_pricing_assistant.setup_custom_fields.setup_custom_fields",
    "sales_pricing_assistant.api.configure_ewaybill_field"
]

override_whitelisted_methods = {
    "frappe.client.validate_link_and_fetch": "sales_pricing_assistant.api.validate_link_and_fetch"
}

# Doc events
doc_events = {
    "Sales Invoice": {
        "before_validate": "sales_pricing_assistant.delivery_note_settlement.validate_sales_invoice_delivery_note",
        "before_submit": "sales_pricing_assistant.delivery_note_settlement.settle_delivery_note_before_submit",
        "on_submit": [
            "sales_pricing_assistant.delivery_note_settlement.settle_delivery_note_on_submit",
            "sales_pricing_assistant.api.fix_serial_no_status_on_submit",
        ],
        "on_cancel": [
            "sales_pricing_assistant.delivery_note_settlement.settle_delivery_note_on_cancel",
            "sales_pricing_assistant.api.fix_serial_no_status_on_cancel",
        ],
    },
    "Delivery Note": {
        "on_submit": "sales_pricing_assistant.api.fix_serial_no_status_on_submit",
        "on_cancel": "sales_pricing_assistant.api.fix_serial_no_status_on_cancel",
    },
}

