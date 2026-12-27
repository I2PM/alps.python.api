"""The program of docs/CHECK_AND_SIMULATE.md, complete. Run it with the path of holiday-request.owl (default: in the
current folder):

    python examples/check_and_simulate.py docs/holiday-request.owl

The parts between the "# [name]" and "# [/name]" lines are shown in the tutorial; a test checks that they match.
"""

import sys
from pathlib import Path

from alps_api import (Alps, MessageSpecification, PassDocument, State, StateKind, Subject, SubjectBehavior, Transition,
                      sisi)


def main(file: Path) -> None:
    # [load]
    doc = PassDocument.load(file)
    for issue in doc.load_issues:
        print(f"{issue.kind.name} in line {issue.line}")
    # [/load]

    # [validate]
    for issue in doc.validate().issues:
        print(f"{issue.severity.name} {issue.rule}: {issue.message}")
    # [/validate]

    # [repair]
    day_time_duration = "http://www.w3.org/2001/XMLSchema#dayTimeDuration"
    decide = doc.element_by_id("Decide", State)
    print(f"invalid duration: {decide.value(Alps.hasSimpleSimDurationMeanValue)}")
    decide.set_value(Alps.hasSimpleSimDurationMeanValue, "PT2H30M", day_time_duration)

    employee = doc.element_by_id("SBD_Employee", SubjectBehavior)
    rejected = employee.create_state("StayAtWork", StateKind.DO)
    rejected.is_end_state = True
    received = employee.create_transition("RejectionReceived", doc.element_by_id("AwaitAnswer", State), rejected)
    received.set_message(doc.element_by_id("Manager", Subject), doc.element_by_id("Rejection", MessageSpecification))
    print(f"findings now: {len(doc.validate().issues)}")
    # [/repair]

    # [simulate]
    model = doc.process_models[0]
    result = sisi.run(model)
    for subject in result.subjects:
        print(f"{subject.name}: {subject.active_duration}")
        print(f"  waiting: {subject.waiting_duration}")
        for state, chance in sorted(subject.end_state_chances.items()):
            print(f"  ends in {state}: {chance * 100:.0f} %")
    # [/simulate]

    # [whatif]
    for duration in ("PT4H", "PT1H", "PT15M"):
        decide.set_value(Alps.hasSimpleSimDurationMeanValue, duration, day_time_duration)
        hours = sisi.run(model).subject("Employee").active_duration.mean_hours
        print(f"Manager decides in {duration}: {hours:.2f} hours")
    # [/whatif]

    # [check]
    doc.element_by_id("ApprovalSent", Transition).delete()
    check = sisi.model_check(model)
    for finding in check.findings:
        print(f"{finding.section.name} {finding}")
    print(check.advice)
    # [/check]


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "holiday-request.owl"))
