import logging

log = logging.getLogger(__name__)


def f(name, n, b):
    log.info("Saved %s" % name)
    x = "a" + b
    print("Hello " + name)
    label = _("Hello {name}").format(name=name)
    if n == 1:
        pass
    return x, label
