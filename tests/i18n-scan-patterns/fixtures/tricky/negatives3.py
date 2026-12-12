def upload(files, n):
    flash(ngettext("%(n)d file", "%(n)d files", n) % {"n": n})
    flash(_("Saved"))
    logger.info("Uploaded %d files", n)
