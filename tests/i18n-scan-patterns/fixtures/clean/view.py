from django.utils.translation import gettext as _, ngettext


def view(name, n):
    a = _("Hello {name}").format(name=name)
    b = ngettext("%(n)d file", "%(n)d files", n) % {"n": n}
    return a, b
