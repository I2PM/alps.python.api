"""ALPS verification for Python: checks whether a PASS model keeps the rules of the abstract model (specification) it
implements. Experimental, like the Java module it follows (alps-verification 0.1.0-SNAPSHOT).

::

    from alps_api import PassDocument, verification

    spec = verification.choose(PassDocument.load("specification.owl"))
    impl = verification.choose(PassDocument.load("implementation.owl"))
    report = verification.verify(spec, impl)
    print(report)            # or report.to_json() for programs and agents

``verify_all`` checks against several specifications, which may implement each other. In both functions
``without_layers`` leaves extension layers out, and ``mode`` decides how unknown parents of messages and links to
missing elements count (``Mode.OPEN_WORLD`` or ``Mode.STRICT``).

What implements what is taken only from ``abstract-pass-ont:implements``, messages from ``rdfs:subClassOf``. The rules
have names such as ``B5``; every finding names its rule, both elements and, for rules about order, an example run. The
documents are not changed. The reports are identical to those of the Java module, whose classes are found here in modules
with the same names (``BehaviorCheck`` in ``_behavior_check``).
"""

from __future__ import annotations

from ._model_verifier import choose, verify, verify_all
from .results import Finding, FindingElement, Mode, Result, Severity, VerificationReport

__all__ = ["verify", "verify_all", "choose", "Mode", "VerificationReport", "Result", "Finding", "FindingElement",
           "Severity"]
