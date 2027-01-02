def migrate(cr, version):
    """Who already uses OW Shield is not asked to set it up."""
    cr.execute("UPDATE waf_config SET setup_done = TRUE")
