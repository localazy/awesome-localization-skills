from django.utils.translation import gettext as _


def view(n, name):
    a = _(f"Hello {name}")
    b = _("Hello %s" % name)
    c = _("Hello {}").format(name)
    d = _("Hello {}".format(name))
    msg = "s" if n != 1 else ""
    flash("Your profile was saved")
    e = _("%s sent %s files")
    return a, b, c, d, msg, e
