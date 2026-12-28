"""The start of the installed Coconut, which also runs its own helpers."""
import sys


def main():
    if sys.argv[1:2] == ["--bridge"]:
        from coconut import bridge
        return bridge.main()
    if sys.argv[1:2] == ["--make-hdd"]:
        del sys.argv[1]
        # A program without a console has no buffered output of its own
        for name, descriptor in (("stdout", 1), ("stderr", 2)):
            if getattr(sys, name) is None:
                setattr(sys, name, open(descriptor, "w", encoding="utf-8",
                                        errors="replace", buffering=1))
        import make_hdd
        return make_hdd.main()
    from coconut.__main__ import main as window
    return window()


sys.exit(main())
