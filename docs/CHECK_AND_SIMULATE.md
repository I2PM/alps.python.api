# Checking and simulating a model

You got a PASS model from someone else, or exported it from a modelling tool. This tutorial finds out what is wrong
with it, repairs it, and calculates how long the process takes. It takes about 10 minutes and builds on
[Getting started](GETTING_STARTED.md). The complete program is
[check_and_simulate.py](../examples/check_and_simulate.py); a test runs it with the test suite.

The same tutorial exists for the other PASS libraries, with the same model and the same output:
[Java](https://github.com/I2PM/alps.java.api/blob/master/docs/CHECK_AND_SIMULATE.md),
[TypeScript](https://github.com/I2PM/alps.typescript.api/blob/main/docs/CHECK_AND_SIMULATE.md),
[C#](https://github.com/I2PM/alps.net.api/blob/main/v2/docs/CHECK_AND_SIMULATE.md) and
[Rust](https://github.com/I2PM/alps.rust.api/blob/main/docs/CHECK_AND_SIMULATE.md).

## 1. The model

Download [holiday-request.owl](holiday-request.owl). An employee asks for a holiday; the manager decides and approves or
rejects it. The states have durations, and the manager's two decisions have chances: 80 % yes, 20 % no. These are the
*SimpleSim* values that the Visio add-in writes.

The simulation, SiSi, is part of the library: the package `alps_api.sisi`. Install the library as described in
[Getting started](GETTING_STARTED.md#1-get-the-library), save the program and the model in the same folder (on GitHub,
use the button *Download raw file*), and run:

```sh
python check_and_simulate.py holiday-request.owl
```

## 2. What the file itself got wrong

Files from other tools often contain small mistakes that a strict reader would refuse. The library reads them, keeps
everything, and tells you what it had to work around:

<!-- snippet: load -->
```python
doc = PassDocument.load(file)
for issue in doc.load_issues:
    print(f"{issue.kind.name} in line {issue.line}")
```

```text
IRI_REPAIRED in line 57
LITERAL_INVALID in line 11
```

An address contained a space (`...#Holiday Request`), which the library repaired. And one value is not valid; more
about it in step 4. `issue.message` explains each one in detail. The library also
logs a warning about them, so you see one more line in the terminal, starting with `Loaded`.

## 3. What the model got wrong

Validation checks the model against the rules of PASS:

<!-- snippet: validate -->
```python
for issue in doc.validate().issues:
    print(f"{issue.severity.name} {issue.rule}: {issue.message}")
```

```text
WARNING send-without-receive: Transition 'RejectionSent': sends MessageSpecification 'Rejection' to Subject 'Employee', whose behaviors never receive it from Subject 'Manager'
```

The manager can send a rejection, but the employee only waits for an approval. Whoever drew this model forgot the
unhappy path: the employee would wait forever.

## 4. Repair both

The invalid value is the time the manager needs: `PT2,5H`, with a decimal comma. The standard wants `PT2H30M`. And the
employee gets the missing path: receive the rejection, and stay at work.

<!-- snippet: repair -->
```python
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
```

```text
invalid duration: PT2,5H
findings now: 0
```

`Alps` holds the names of all properties of the ALPS ontology; `value` and `set_value` work with any of them.

## 5. How long does it take?

SiSi goes through all paths of all subjects, waits where a subject waits for a message, and calculates times and
chances:

<!-- snippet: simulate -->
```python
model = doc.process_models[0]
result = sisi.run(model)
for subject in result.subjects:
    print(f"{subject.name}: {subject.active_duration}")
    print(f"  waiting: {subject.waiting_duration}")
    for state, chance in sorted(subject.end_state_chances.items()):
        print(f"  ends in {state}: {chance * 100:.0f} %")
```

```text
Employee: mean 3:38 h, sd 0:24 h, min 2:50 h, max 3:50 h
  waiting: mean 2:30 h, sd 0:00 h, min 2:30 h, max 2:30 h
  ends in PlanHoliday: 80 %
  ends in StayAtWork: 20 %
Manager: mean 2:30 h, sd 0:00 h, min 2:30 h, max 2:30 h
  waiting: mean 0:00 h, sd 0:00 h, min 0:00 h, max 0:00 h
  ends in Finished: 100 %
```

A holiday request takes the employee 3 hours and 38 minutes on average, of which 2 and a half are waiting for the
manager. *sd* is the standard deviation, *min* and *max* are the shortest and the longest way through the process. In
one of five cases it ends with staying at work. The chances are weights: SiSi makes them add up to 100 %, so 80 and 20
mean the same as 0.8 and 0.2. To calculate with the times, use `active_duration.mean`, `.min` and `.max`: they are
`timedelta`s.

## 6. What if?

What would change if the manager decided faster? Change the value and simulate again:

<!-- snippet: whatif -->
```python
for duration in ("PT4H", "PT1H", "PT15M"):
    decide.set_value(Alps.hasSimpleSimDurationMeanValue, duration, day_time_duration)
    hours = sisi.run(model).subject("Employee").active_duration.mean_hours
    print(f"Manager decides in {duration}: {hours:.2f} hours")
```

```text
Manager decides in PT4H: 5.13 hours
Manager decides in PT1H: 2.13 hours
Manager decides in PT15M: 1.38 hours
```

The whole process follows the manager's time: every hour saved there is an hour saved for the employee.

## 7. The model check

Behind the button *Model Check* in the Visio add-in is the same simulation, but it only reports what looks wrong.
Suppose someone deletes the transition with which the manager sends the approval:

<!-- snippet: check -->
```python
doc.element_by_id("ApprovalSent", Transition).delete()
check = sisi.model_check(model)
for finding in check.findings:
    print(f"{finding.section.name} {finding}")
print(check.advice)
```

```text
CONSTRUCTION ERROR [Manager] state: SendApproval - send states must have at least one out-going send transition.
CONSTRUCTION WARNING [Manager] The message > Approval < is defined to be send in the SID but never send in SBD
ADDITIONAL WARNING [Employee] receive transition: ApprovalReceived - could not get a response from: Manager asking for message: Approval - in response to message: Request
ADDITIONAL WARNING [Manager] shape: SendApproval not in a valid path 
RUNTIME_CHANCE NOTE [Manager] Note: Sum of chances to reach an end states in subject Manager is: 0.2 . -> This could be an indicator for errors if the behavior is linear (should be close to 1,0) . However, if your behavior is cyclic, this is relatively normal.
Fix the construction problems first (structure: messages of the SID that a behavior never sends or receives, missing start states, transitions without partner or message), then check again. The other findings are often consequences of them: ignore them until there are no construction problems.
```

One missing arrow causes five findings. They come in sections: *construction* problems are mistakes in the model
itself, the others are often only their consequences. So fix the first ones first and check again, as the advice says.
`check.to_json()` gives the same result to other programs.

## The complete output

<!-- output -->
```text
IRI_REPAIRED in line 57
LITERAL_INVALID in line 11
WARNING send-without-receive: Transition 'RejectionSent': sends MessageSpecification 'Rejection' to Subject 'Employee', whose behaviors never receive it from Subject 'Manager'
invalid duration: PT2,5H
findings now: 0
Employee: mean 3:38 h, sd 0:24 h, min 2:50 h, max 3:50 h
  waiting: mean 2:30 h, sd 0:00 h, min 2:30 h, max 2:30 h
  ends in PlanHoliday: 80 %
  ends in StayAtWork: 20 %
Manager: mean 2:30 h, sd 0:00 h, min 2:30 h, max 2:30 h
  waiting: mean 0:00 h, sd 0:00 h, min 0:00 h, max 0:00 h
  ends in Finished: 100 %
Manager decides in PT4H: 5.13 hours
Manager decides in PT1H: 2.13 hours
Manager decides in PT15M: 1.38 hours
CONSTRUCTION ERROR [Manager] state: SendApproval - send states must have at least one out-going send transition.
CONSTRUCTION WARNING [Manager] The message > Approval < is defined to be send in the SID but never send in SBD
ADDITIONAL WARNING [Employee] receive transition: ApprovalReceived - could not get a response from: Manager asking for message: Approval - in response to message: Request
ADDITIONAL WARNING [Manager] shape: SendApproval not in a valid path 
RUNTIME_CHANCE NOTE [Manager] Note: Sum of chances to reach an end states in subject Manager is: 0.2 . -> This could be an indicator for errors if the behavior is linear (should be close to 1,0) . However, if your behavior is cyclic, this is relatively normal.
Fix the construction problems first (structure: messages of the SID that a behavior never sends or receives, missing start states, transitions without partner or message), then check again. The other findings are often consequences of them: ignore them until there are no construction problems.
```

## Where to go next

- `sisi.reports.html(result, title)` returns the results as a web page, `sisi.reports.subjects_csv(result)` as a table;
  write the text to a file.
- [SiSi](../README.md#sisi-model-check-and-simulation) can be used without programming, too:
  `alps-sisi model.owl --html report.html`
- [Working together on a model](WORKING_TOGETHER.md): several people, git, and servers.
