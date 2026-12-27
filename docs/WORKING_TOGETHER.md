# Working together on a model

This tutorial shows how several people, or several programs, work on one PASS model without losing each other's
changes: with files, with git, and with a model on a server. It takes about 10 minutes and builds on
[Getting started](GETTING_STARTED.md). The complete program is
[working_together.py](../examples/working_together.py); a test runs it with the test suite. To run it yourself, install
the library as described [there](GETTING_STARTED.md#1-get-the-library), save the program in the same folder, and run:

```sh
python working_together.py
```

The same tutorial exists for the other PASS libraries, with the same model and the same output:
[Java](https://github.com/I2PM/alps.java.api/blob/master/docs/WORKING_TOGETHER.md),
[TypeScript](https://github.com/I2PM/alps.typescript.api/blob/main/docs/WORKING_TOGETHER.md),
[C#](https://github.com/I2PM/alps.net.api/blob/main/v2/docs/WORKING_TOGETHER.md) and
[Rust](https://github.com/I2PM/alps.rust.api/blob/main/docs/WORKING_TOGETHER.md).

## 1. A model to share

A customer sends an order and is done. `save_as` stores the document at a **location**, here a file
(`file` is a `pathlib.Path`; a string works too):

<!-- snippet: setup -->
```python
doc = PassDocument.create("http://example.org/order")
layer = doc.create_process_model("OrderProcess").create_layer("BaseLayer")
customer = layer.create_subject("Customer")
customer.set_label("Customer", "en")
behavior = customer.create_base_behavior("SBD_Customer")
send_order = behavior.create_state("SendOrder", StateKind.SEND)
done = behavior.create_state("Done", StateKind.DO)
done.is_end_state = True
shop = layer.create_subject("Shop")
order = layer.create_message_specification("Order")
behavior.create_transition("OrderSent", send_order, done).set_message(shop, order)
doc.save_as(file)
```

A `.ttl` file is written in *canonical Turtle*: one statement per line, sorted. Every PASS library writes exactly the
same text for the same model, so changes stay small and easy to compare.

## 2. Two people open it

Anna and Ben open the same file. Ben adds a German label and saves; `save()` writes the model back to where it was
opened:

<!-- snippet: open -->
```python
anna = PassDocument.open(file)
ben = PassDocument.open(file)

ben.element_by_id("Customer", Subject).set_label("Kunde", "de")
ben.save()
print("Ben: saved")
```

```text
Ben: saved
```

## 3. Nobody's work is overwritten

Anna doesn't know about Ben's change. She adds a state *Pay* between sending the order and the end, and saves too:

<!-- snippet: conflict -->
```python
annas_behavior = anna.element_by_id("SBD_Customer", SubjectBehavior)
pay = annas_behavior.create_state("Pay", StateKind.DO)
order_sent = anna.element_by_id("OrderSent", Transition)
end = order_sent.target
order_sent.target = pay
annas_behavior.create_transition("Paid", pay, end)
try:
    anna.save()
except ConcurrentChangeError:
    print("Anna: not saved, someone else was faster")
```

```text
Anna: not saved, someone else was faster
```

`save()` raised a `ConcurrentChangeError`: it noticed that the file is no longer the one Anna opened. It wrote
nothing, and Anna's document still has her changes.

## 4. Merge both changes

`merge_with_stored()` combines Anna's changes with what is stored now. What either of them added or removed is added or
removed. There is no conflict, because they changed different things, so Anna can save the merged document:

<!-- snippet: merge -->
```python
merge = anna.merge_with_stored()
print(f"Anna: merged, conflicts: {len(merge.conflicts)}")
anna = merge.merged
anna.save()

now = PassDocument.open(file)
print(f"labels: [{', '.join(now.element_by_id('Customer', Subject).labels.values())}]")
print(f"states: [{', '.join(s.id for s in now.element_by_id('SBD_Customer', SubjectBehavior).states)}]")
```

```text
Anna: merged, conflicts: 0
labels: [Kunde, Customer]
states: [Done, Pay, SendOrder]
```

Continue with the merged document afterwards: it knows the state that is stored now.

## 5. When both change the same thing

Now both change the English label, each in their own way. That needs a decision:

<!-- snippet: collision -->
```python
ben = PassDocument.open(file)
ben.element_by_id("Customer", Subject).set_label("Buyer", "en")
ben.save()
anna.element_by_id("Customer", Subject).set_label("Client", "en")

merge = anna.merge_with_stored()
for conflict in merge.conflicts:
    print(f"{conflict.kind.name}: {conflict.text[conflict.text.index('base'):]}")
anna = merge.merged
anna.element_by_id("Customer", Subject).set_label("Client", "en")    # Anna decides
anna.save()
print(f"now: {PassDocument.open(file).element_by_id('Customer', Subject).label}")
```

```text
VALUE: base: "Customer"@en | ours: "Client"@en | theirs: "Buyer"@en
now: Client
```

The conflict shows what the label was before (`base`), what Anna made of it (`ours`) and what is stored (`theirs`).
The merged document holds both labels until someone decides; setting the label replaces them.

There are three kinds of conflicts:

- `VALUE`: both changed something that can only have one value: a label in one language, the target of a transition,
  the initial state of a behavior, a duration.
- `DELETED`: one deleted an element that the other changed.
- `INVALID`: the merged model breaks a rule of PASS that neither version broke.

## 6. The same model in another format

A model keeps its **content hash**, whatever format it is saved in. Two files with the same hash hold the same model:

<!-- snippet: hash -->
```python
anna.save(folder / "order-process.owl")
copy = PassDocument.load(folder / "order-process.owl")
print(f"same content: {str(copy.content_hash() == anna.content_hash()).lower()}")
```

```text
same content: true
```

## 7. With git

Keep the model as a `.ttl` file in a git repository: then you have its whole history, and every change is a few
readable lines. The library is also git's merge driver for PASS models. Add this line to the file `.gitattributes`
in the repository:

```text
*.ttl text eol=lf merge=pass
```

The merge driver is the command `alps`, which was installed with the library. Git must find it, also when your virtual
environment is not active, so ask for its full path:

```sh
python -c "import shutil; print(shutil.which('alps'))"
```

and tell git once, on each computer, how to merge. Put your path in place of `/path/to/alps`; on Windows, write it with
`/` instead of `\`, such as `C:/pass/.venv/Scripts/alps.exe`, and if it contains spaces, put it in single quotes:

```sh
git config --global merge.pass.driver "/path/to/alps merge %O %A %B --path %P"
```

From then on, `git merge` and `git pull` merge models as in steps 4 and 5. If there is a conflict, git marks the file
as usual; the conflicts are listed in comments at its top. Fix the model in any tool, save it, and `git add` it. The
merge button on GitHub or GitLab does not use merge drivers, so merge such branches on your computer.

The same command converts models that are not in Turtle yet:

```sh
alps convert model.owl model.ttl --format canonical
```

## 8. On a server

A model can also live on a server that everyone works with: a *triple store* such as
[Apache Jena Fuseki](https://jena.apache.org/documentation/fuseki2/) or
[Oxigraph](https://github.com/oxigraph/oxigraph). Only the location changes; opening, saving, noticing changes and
merging work as with the file above:

<!-- snippet: server -->
```python
location = HttpLocation.graph("https://example.org/models/data", "http://example.org/order",
                              credentials=Credentials.basic(user, password))
doc.save_as(location)                    # put the model there
shared = PassDocument.open(location)     # and from now on work as with a file
shared.save()
```

Without a login, the address alone is enough, for example from a configuration file:
`PassDocument.open("https://example.org/models/data?graph=http%3A%2F%2Fexample.org%2Forder")`. To try it on your own
computer, start Oxigraph with `oxigraph serve` and use `http://localhost:7878/store`.

## The complete output

<!-- output -->
```text
Ben: saved
Anna: not saved, someone else was faster
Anna: merged, conflicts: 0
labels: [Kunde, Customer]
states: [Done, Pay, SendOrder]
VALUE: base: "Customer"@en | ours: "Client"@en | theirs: "Buyer"@en
now: Client
same content: true
```

## Where to go next

- [Checking and simulating a model](CHECK_AND_SIMULATE.md): find the mistakes in a model from another tool, and how long
  the process takes.
- The README on [files and servers](../README.md#files-and-other-places) and on
  [merging](../README.md#merging-models-and-git).
