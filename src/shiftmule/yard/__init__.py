"""Yard: know which hosts can take a playbook before the change window opens.

Four small, optional pieces, all on the control node:

* :mod:`shiftmule.yard.census` — one POSIX script per host, a postcard back.
* :mod:`shiftmule.yard.contract` — a playbook's ``needs:`` checked per host.
* :mod:`shiftmule.change` — the change stamp (``--change``) and its gate.
* :mod:`shiftmule.yard.pack` — one HTML evidence pack per change id.

A playbook with no ``needs:`` and a project with no ``policy:`` behave exactly
as they did before any of this existed.
"""
