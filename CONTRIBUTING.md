# Contributing to PLNC File Transfer

Thank you for considering a contribution.

## Before opening an issue

- Search existing issues to avoid duplicates.
- For a bug, include the operating system, Python version, steps to reproduce, expected behavior, actual behavior, and relevant Activity log messages.
- Remove private information from logs and screenshots.
- Do not attach confidential files or credentials.

## Development setup

PLNC has no third-party Python dependencies. Install Python 3.9+ and Tkinter, then clone the repository.

Run the checks before submitting a change:

```bash
python -m py_compile plnc_gui.py
python -m unittest discover -s tests -v
```

On Linux, install Tkinter if needed:

```bash
sudo apt install python3-tk
```

## Pull requests

- Keep changes focused and explain the problem they solve.
- Add or update tests for behavior changes and bug fixes.
- Update `README.md` and `CHANGELOG.md` when user-visible behavior changes.
- Preserve compatibility with older PLNC scripts unless a breaking change is explicitly proposed and documented.
- Do not add a runtime dependency without explaining why it is necessary.
- Never commit local settings, private data, or generated transfer files.

All contributions are licensed under the repository's MIT License when submitted for inclusion.
