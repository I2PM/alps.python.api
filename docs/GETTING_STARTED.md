# Getting started with alps.python.api

This tutorial builds a small PASS process model in code, saves it, loads it again, reads and changes it, checks it
for mistakes and walks through it the way a workflow engine would. It takes about 15 minutes. The complete program
is [getting_started.py](../examples/getting_started.py). A test runs it with the test suite, so the code and the
output shown here are always up to date.

The same tutorial exists for the other PASS libraries, with the same model and the same output:
[Java](https://github.com/I2PM/alps.java.api/blob/master/docs/GETTING_STARTED.md),
[TypeScript](https://github.com/I2PM/alps.typescript.api/blob/main/docs/GETTING_STARTED.md),
[C#](https://github.com/I2PM/alps.net.api/blob/main/v2/docs/GETTING_STARTED.md) and
[Rust](https://github.com/I2PM/alps.rust.api/blob/main/docs/GETTING_STARTED.md).

## 1. Get the library

You need [Python](https://www.python.org/downloads/) 3.10 or later. Make a folder for the tutorials, open a terminal
in it, and create a virtual environment there, a place for the libraries of this one project:

```sh
python -m venv .venv
.venv\Scripts\activate              # Windows
source .venv/bin/activate           # Linux and macOS (use python3 in the line before)
```

If PowerShell refuses to run the activation script, use the Command Prompt (`cmd`) instead. Activate the environment
again in every new terminal. Then install the library from the
[release](https://github.com/I2PM/alps.python.api/releases/tag/v1.2.0); pip also fetches the two libraries it needs:

```sh
pip install https://github.com/I2PM/alps.python.api/releases/download/v1.2.0/alps_python_api-1.2.0-py3-none-any.whl
```

Save the [program](../examples/getting_started.py) as `getting_started.py` in the folder (on GitHub, use the button
*Download raw file*) and run it. It writes its files to the current folder, or to the one you name after it:

```sh
python getting_started.py
```

Everything below is in the package `alps_api`; the program imports `PassDocument`, `StateKind` and the
element types it looks up (`Subject`, `SubjectBehavior`, `Transition`) from it.

## 2. The parts of a PASS model

A PASS model describes a process as **subjects** (the actors, such as a customer and a shop) that exchange
**messages**. Each subject has a **behavior**: **states** connected by **transitions**. There are three main kinds of
states: in a *send* state the subject sends a message, in a *receive* state it waits for one, and in a *do* state it
does something on its own.

In the library, these parts contain each other:

```
PassDocument                  a file
└─ ProcessModel               a process
   └─ ModelLayer              a layer of the model (ALPS); simple models have one
      ├─ Subject              an actor
      │  └─ SubjectBehavior   what the subject does
      │     ├─ State
      │     └─ Transition     from one state to another
      ├─ MessageSpecification a kind of message
      └─ MessageExchange      who sends which message to whom
```

Every element is created by the element that contains it, and every element has an ID (`hasModelComponentID`, in
Python `element.id`) that you choose when you create it.

## 3. Create a model

A customer orders something from a shop, and the shop delivers it. First the document, the model, its layer, the two
subjects and the two kinds of message:

<!-- snippet: create -->
```python
doc = PassDocument.create("http://example.org/order")
model = doc.create_process_model("OrderProcess")
layer = model.create_layer("BaseLayer")

customer = layer.create_subject("Customer")
customer.set_label("Customer", "en")
customer.set_label("Kunde", "de")
customer.is_start_subject = True
shop = layer.create_subject("Shop")
shop.set_label("Shop", "en")

order = layer.create_message_specification("Order")
order.set_label("Order", "en")
delivery = layer.create_message_specification("Delivery")
delivery.set_label("Delivery", "en")
```

The base IRI (`http://example.org/order`) names the model on the web; each element gets an IRI made of it and the ID.
Labels are the names that people see, in as many languages as you like. The start subject is the one that begins
the process.

Then the behaviors. The customer sends the order, waits for the delivery and is done; the shop waits for an order,
sends the delivery and is done:

<!-- snippet: behaviors -->
```python
customer_behavior = customer.create_base_behavior("SBD_Customer")
send_order = customer_behavior.create_state("SendOrder", StateKind.SEND)    # the first state is the initial state
await_delivery = customer_behavior.create_state("AwaitDelivery", StateKind.RECEIVE)
enjoy = customer_behavior.create_state("Enjoy", StateKind.DO)
enjoy.is_end_state = True
customer_behavior.create_transition("OrderSent", send_order, await_delivery).set_message(shop, order)
customer_behavior.create_transition("DeliveryReceived", await_delivery, enjoy).set_message(shop, delivery)

shop_behavior = shop.create_base_behavior("SBD_Shop")
await_order = shop_behavior.create_state("AwaitOrder", StateKind.RECEIVE)
send_delivery = shop_behavior.create_state("SendDelivery", StateKind.SEND)
done = shop_behavior.create_state("Done", StateKind.DO)
done.is_end_state = True
shop_behavior.create_transition("OrderReceived", await_order, send_delivery).set_message(customer, order)
shop_behavior.create_transition("DeliverySent", send_delivery, done).set_message(customer, delivery)
```

A transition gets its kind from its source state: leaving a send state, it is a send transition.
`set_message(partner, message)` says what is sent or received and with whom. It also creates the matching message
exchange (such as "Customer sends Order to Shop"), so you never write those by hand.

## 4. Save it

<!-- snippet: save -->
```python
doc.save(folder / "order-process.owl")      # RDF/XML, as the PASS tools write it
doc.save(folder / "order-process.ttl")      # the same model in Turtle
```

`save` takes a `pathlib.Path` or a string. The format is taken from the file extension: `.owl`, `.rdf` and `.xml`
for RDF/XML, `.ttl` for Turtle, `.jsonld` and `.json` for JSON-LD and `.nt` for N-Triples. The `.owl` file opens in
the other PASS tools, such as the [Visio add-in](https://github.com/MatthesElstermann/ALPS-Visio-Add-In).

## 5. Open a model and read it

`PassDocument.open` reads any of the formats, and remembers where the model came from. This walks through every
subject, its states and their transitions:

<!-- snippet: read -->
```python
loaded = PassDocument.open(folder / "order-process.owl")
for m in loaded.process_models:
    for subject in m.subjects:
        print(f"Subject {subject.label or '?'}"
              + (" (start subject)" if subject.is_start_subject else ""))
        for state in subject.base_behavior.states:
            print(f"  {state.kind.name} state {state.id or '?'}"
                  + (" [initial]" if state.is_initial_state else "")
                  + (" [end]" if state.is_end_state else ""))
            for t in state.outgoing_transitions:
                print(f"    {t.kind.name} -> {t.target.id if t.target else '?'}"
                      + (f", message {t.message_type.label}" if t.message_type else "")
                      + (f", partner {t.partner.label}" if t.partner else ""))
```

```text
Subject Customer (start subject)
  RECEIVE state AwaitDelivery
    RECEIVE -> Enjoy, message Delivery, partner Shop
  DO state Enjoy [end]
  SEND state SendOrder [initial]
    SEND -> AwaitDelivery, message Order, partner Shop
Subject Shop
  ...
```

Values that a model may lack are `None`: a subject without a label, a transition without a target. This step
checks for them; the later steps use the values of this model directly, because they know it has them.
`label` gives the English label if there is one, else the label without a language, else the first one. Kinds are
enums; `.name` gives the name of the constant (`SEND`, `RECEIVE`, `DO`), which is the same in every PASS library.

Lists of elements are sorted by IRI, here by ID: the same order every time and in every PASS library, but not the
order of the process. Sort them yourself if you need another order, for example by label. To follow the process,
start at the initial state and follow the transitions, as in step 9.

## 6. Find elements

Every element can be found by its ID. Give the kind you expect, and you get an element of that type (a type checker
sees `Subject | None`), or `None` if there is none of that kind:

<!-- snippet: find -->
```python
found = loaded.element_by_id("Customer", Subject)
for language, text in found.labels.items():
    print(f"{language}: {text}")
for exchange in loaded.process_models[0].message_exchanges:
    print(f"{exchange.message_type.label} from {exchange.sender.label} to {exchange.receiver.label}")
```

```text
de: Kunde
en: Customer
Delivery from Shop to Customer
Order from Customer to Shop
```

`labels` is a dictionary from language tag to label, sorted by tag. The two message exchanges were created by
`set_message` in step 3. `loaded.elements(Subject)` lists all elements of one kind.

## 7. Check the model for mistakes

Suppose the shop should check its stock before it delivers. Add the new state, but don't connect it yet, and
validate the model:

<!-- snippet: validate -->
```python
shop_sbd = loaded.element_by_id("SBD_Shop", SubjectBehavior)
check_stock = shop_sbd.create_state("CheckStock", StateKind.DO)   # not connected yet
report = loaded.validate()
print(f"conforms: {str(report.conforms).lower()}")
for issue in report.issues:
    print(f"{issue.severity.name} {issue.rule}: {issue.message}")
```

```text
conforms: true
WARNING state-dead-end: State 'CheckStock': has no outgoing transition and is not an end state
WARNING state-unreachable: State 'CheckStock': cannot be reached from the initial state of its behavior
```

Python writes a boolean as `True`; `str(...).lower()` prints `true`, as the other languages do, so that the output
is the same in every library.

Each finding has a severity, a rule name and a message:

- `ERROR`: the model breaks a rule of PASS, for example a state that is both a send state and an end state. A model
  *conforms* if it has no errors.
- `WARNING`: probably a mistake, or something unfinished, like the new state here.
- `INFO`: unusual, but it may be intended.

Validation only reads the model; it never changes it. With `ValidationOptions` you choose checks
(`only(...)`, `without(...)`), switch rules off (`disable("behavior-priority")`) and validate automatically on
loading or saving; see [Features](../README.md#features).

## 8. Change the model

Now connect the new state: the transition `OrderReceived` leads to it instead, and a new transition leads on to
sending the delivery. Then validate again and save. `save()` writes the model back to the file it was opened from:

<!-- snippet: fix -->
```python
order_received = loaded.element_by_id("OrderReceived", Transition)
send_delivery_state = order_received.target
order_received.target = check_stock
shop_sbd.create_transition("StockChecked", check_stock, send_delivery_state)
report = loaded.validate()
print(f"conforms: {str(report.conforms).lower()}, issues: {len(report.issues)}")
loaded.save()      # back to the file it was opened from
```

```text
conforms: true, issues: 0
```

The warnings are gone. Changes keep the model consistent: setting `target`
replaces the old target in every form the file states it, and `element.delete()` removes an element with everything
that only exists for it (a deleted state takes its transitions along, a deleted subject its behaviors and message
exchanges).

## 9. Walk through the process

A program that reads a model many times, such as a workflow engine or a simulator, takes a **snapshot**: an
immutable copy of the model as plain Python objects that point to each other directly. This starts each subject at
its initial state and follows the transitions to the end. For each message sent on the way, it also finds where the
message is received:

<!-- snippet: snapshot -->
```python
snapshot = loaded.process_models[0].snapshot()
for subject in snapshot.subjects:
    state = subject.base_behavior.initial_state
    path = f"{subject.name}: {state.name}"
    while not state.is_end_state:
        t = state.outgoing_transitions[0]
        if t.is_send:
            for receive in snapshot.matching_receives(t):
                print(f"{t.message_type.name} is received by {receive.behavior.subject.name}"
                      f" in {receive.source.name}")
        state = t.target
        path += f" -> {state.name}"
    print(path)
```

```text
Order is received by Shop in AwaitOrder
Customer: SendOrder -> AwaitDelivery -> Enjoy
Delivery is received by Customer in AwaitDelivery
Shop: AwaitOrder -> CheckStock -> SendDelivery -> Done
```

`name` is the element's ID. Here every state has one way out, so the walk takes the first transition; a real engine
would choose among them. A snapshot does not follow later changes to the document: take a new one after editing.

## The complete output

<!-- output -->
```text
Subject Customer (start subject)
  RECEIVE state AwaitDelivery
    RECEIVE -> Enjoy, message Delivery, partner Shop
  DO state Enjoy [end]
  SEND state SendOrder [initial]
    SEND -> AwaitDelivery, message Order, partner Shop
Subject Shop
  RECEIVE state AwaitOrder [initial]
    RECEIVE -> SendDelivery, message Order, partner Customer
  DO state Done [end]
  SEND state SendDelivery
    SEND -> Done, message Delivery, partner Customer
de: Kunde
en: Customer
Delivery from Shop to Customer
Order from Customer to Shop
conforms: true
WARNING state-dead-end: State 'CheckStock': has no outgoing transition and is not an end state
WARNING state-unreachable: State 'CheckStock': cannot be reached from the initial state of its behavior
conforms: true, issues: 0
Order is received by Shop in AwaitOrder
Customer: SendOrder -> AwaitDelivery -> Enjoy
Delivery is received by Customer in AwaitDelivery
Shop: AwaitOrder -> CheckStock -> SendDelivery -> Done
```

## Where to go next

- **[Working together on a model](WORKING_TOGETHER.md)**: several people change one model without losing anything; with
  git, and on a server.
- **[Checking and simulating a model](CHECK_AND_SIMULATE.md)**: what is wrong with a model from another tool, and how
  long the process takes.
- **Your own models.** Open a model from the Visio add-in or another PASS tool with `PassDocument.open(path)` and
  print it as in step 5. Models with several layers, extensions and interface subjects are described in the
  [README](../README.md#features).
- **Everything else in a model.** Properties without a typed property, such as SimpleSim values or the 2D layout, are
  read and written by IRI: `state.value(Alps.hasSimpleSimDurationMeanValue)`, `state.set_value(...)`,
  `subject.related(...)`. See the [Quick start](../README.md#quick-start).
