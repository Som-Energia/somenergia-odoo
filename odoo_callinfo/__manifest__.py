# -*- coding: utf-8 -*-
{
    'name': "odoo_callinfo",

    'summary': """
        Integration Odoo and Tomàtic / CallInfo""",

    'description': """
        Integration Odoo and Tomàtic / CallInfo
    """,

    'author': "Pere Montagud Ferragud ",
    'website': "https://www.somenergia.coop/",
    'category': 'Uncategorized',
    'version': '16.0.0.2.0',
    'license': 'AGPL-3',

    # any module necessary for this one to work correctly
    'depends': [
        'base',
        'crm',
        'crm_phonecall',
        'mail',
    ],

    # always loaded
    'data': [
        'data/data.xml',
        'security/project_category_security.xml',
        'security/erp_contract_security.xml',
        'security/ir.model.access.csv',
        'views/som_erp_contract_views.xml',
        'views/crm_phonecall_view.xml',
        'views/product_category.xml',
        'views/res_partner_views.xml',
        'report/crm_phonecall_report_view.xml',
    ],
    # only loaded in demonstration mode
    'demo': [
    ],
}
