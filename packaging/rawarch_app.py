"""Entry point of the single-file build: with a command (archive, restore, verify, info) or an option such as
--version it is the rawarch CLI; otherwise, double-clicked or with a folder, it opens the GUI."""
import sys

CLI = {"archive", "restore", "verify", "info"}


def main():
    # Finder can pass -psn_* arguments when launching a .app: they are not CLI arguments.
    a = [x for x in sys.argv[1:] if not x.startswith("-psn_")]
    if a and (a[0] in CLI or a[0].startswith("-")):
        import rawarch
        rawarch.main()
    else:
        import rawarch_gui
        rawarch_gui.main()


if __name__ == "__main__":
    main()
