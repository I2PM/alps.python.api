# alps.python.api

A Python library to load, inspect, edit and save **subject-oriented process models** in the PASS standard: the
[Standard PASS ontology](https://github.com/I2PM/Standard-PASS-Ontology), extended by the
[Abstract Layered PASS ontology (ALPS_ONT)](https://github.com/MatthesElstermann/ALPS_ONT). It is the Python
counterpart of [alps.java.api](https://github.com/I2PM/alps.java.api), built on [rdflib](https://rdflib.dev/).

> **Version 1.2.0**, the counterpart of alps.java.api 1.2.0. It implements Standard PASS 1.1.0 and ALPS 0.9.0 (unreleased changes: 0.9.1). It
> offers everything the Java library does: loading, inference, typed views, editing, saving, models on servers, merging,
> validation, snapshots, and SiSi with its model check. All give exactly the Java library's results, on every model of
> the shared conformance suite and on 30 real models, and statement for statement when editing (see
> [Same results as alps.java.api](#same-results-as-alpsjavaapi) for the few differences of the platform). Within
> version 1, everything except `alps_api.sisi` and `alps_api.verification` keeps its compatibility: minor versions only add
> to the API. Both are experimental, like their Java counterparts, and may still change. See [CHANGELOG.md](https://github.com/I2PM/alps.python.api/blob/main/CHANGELOG.md).

**New to the library?** Three short tutorials:

1. [Getting started](https://github.com/I2PM/alps.python.api/blob/main/docs/GETTING_STARTED.md): build, save, open, check and walk through a small model (15 minutes)
2. [Working together](https://github.com/I2PM/alps.python.api/blob/main/docs/WORKING_TOGETHER.md): several people on one model, with files, git or a server
   (10 minutes)
3. [Checking and simulating](https://github.com/I2PM/alps.python.api/blob/main/docs/CHECK_AND_SIMULATE.md): find the mistakes in a model from another tool, and how
   long the process takes (10 minutes)

## Installing

```sh
pip install https://github.com/I2PM/alps.python.api/releases/download/v1.2.0/alps_python_api-1.2.0-py3-none-any.whl
```

or, from a clone, `pip install .`. Python 3.10 or later; the dependencies are rdflib and pySHACL.

## Quick start

Open a model, change it and save it back:

```python
from alps_api import PassDocument, Subject

doc = PassDocument.open("order-process.owl")      # RDF/XML, JSON-LD, Turtle, N-Triples

for model in doc.process_models:
    for subject in model.subjects:
        print(subject.label, subject.kind.name, "(start)" if subject.is_start_subject else "")
        for behavior in subject.behaviors:
            for state in behavior.states:
                print("  ", state.kind.name, state.label)

shop = doc.element_by_id("Shop", Subject)         # a Subject, or None; without a kind: any element
shop.set_label("Laden", "de")
doc.save()                                        # back to the file it was opened from
```

Create a new one. Elements are created by what contains them:

```python
from alps_api import PassDocument, StateKind

doc = PassDocument.create("http://example.org/order")
layer = doc.create_process_model("OrderProcess").create_layer("Base")
customer, shop = layer.create_subject("Customer"), layer.create_subject("Shop")
customer.is_start_subject = True
order = layer.create_message_specification("Order")
sbd = customer.create_base_behavior("SBD_Customer")
send = sbd.create_state("SendOrder", StateKind.SEND)       # the first state becomes the initial state
done = sbd.create_state("Done", StateKind.DO)
done.is_end_state = True
sbd.create_transition("Sent", send, done).set_message(shop, order)   # also finds or creates the message exchange

report = doc.validate()                                 # modelling mistakes and incomplete parts
print(report.conforms, report.count_by_rule())

doc.save("out.owl")                                     # links in both directions; Links.AS_STATED for exact output
```

Everything without a typed property, such as SimpleSim values, is read and written by the IRI of its property:

```python
from alps_api import Alps, StandardPass

send.set_value(Alps.hasSimpleSimDurationMeanValue, "PT5M", "http://www.w3.org/2001/XMLSchema#dayTimeDuration")
print(send.value(Alps.hasSimpleSimDurationMeanValue))   # PT5M
print(customer.related(StandardPass.containsBehavior))  # generic links; the inverse is read automatically
```

Names follow Python conventions (`subject.base_behavior`, `state.outgoing_transitions`), but the concepts, kinds
and rules are those of the Java library: what one reads from a model, the other reads too.

## Features

- Load RDF/XML, JSON-LD, Turtle and N-Triples; RDF/XML and JSON-LD are told apart by content, so an `.owl` file
  that Protégé saved as JSON-LD loads too. Save in any of them.
- Typed views for process models, layers, subjects, behaviors, states, transitions, conditions, message
  specifications and message exchanges, with kinds (enums) instead of a class per ontology class.
- Editing that keeps the model consistent and writes what the PASS tools write: create layers, subjects,
  behaviors, states, transitions, messages and message exchanges; settable properties (`state.is_end_state = True`,
  `transition.source = s`, `subject.is_start_subject = True`); `transition.set_message(partner, message)` and
  `set_timeout(timedelta)`. Moving the initial state, re-targeting a transition or deleting an element updates every
  related statement; `element.delete()` takes along what only exists for the element.
- Reading through inference over the bundled ontologies: class and property hierarchies, and every
  `owl:inverseOf` pair, so links read from both ends however the file states them.
- Saving writes links in both directions by default, and is stable (saving a saved file changes nothing).
- Tolerant loading: invalid IRIs written by PASS tools (`...#[Test]_Model`, `.../SID 18`) are repaired the same
  way as in Java and reported, or refused with `IriHandling.STRICT`. Values that do not match their datatype (a
  duration `P1DT`) are kept unchanged and reported; rdflib's own normalization of values is switched off while
  loading, so nothing in the data changes.
- Validation (`doc.validate()`) with the same checks, rules, severities and messages as the Java library: structure
  (SHACL shapes, run with pySHACL), contradictions (disjoint types), link types, behaviors (reachability, dead ends,
  transitions that do not fit their state) and interaction (sends without receives and the other way round). It
  runs only when asked, or on load or save if switched on (`ValidationOptions`), and can refuse to save a model
  with errors.
- Snapshots (`model.snapshot()`): immutable plain-Python copies of a model whose objects point to each other
  directly, for programs that read a model many times, such as a workflow engine or a simulator. Walking all
  transitions of a model takes microseconds instead of milliseconds. `snap.matching_receives(send)` finds where a
  sent message can be received.
- Models live in files or on a server: `PassDocument.open` and `save()` work the same with a file, a triple store
  (Apache Jena Fuseki, Oxigraph and others) or any web address, and never overwrite the changes of others.
- Merging: two edits of one model are combined, collisions reported; also as git's merge driver. A canonical Turtle
  form keeps git diffs small, and a content hash tells whether two files hold the same model.
- A command line to convert, compare and merge models without programming (see below).
- `StandardPass` and `Alps` hold the IRIs of all ontology terms as strings.
- Two dependencies: rdflib and pySHACL. The Standard PASS 1.1.0 and ALPS 0.9.1 ontologies are bundled.
- Safe with models from other people: files made to use up memory or to contact other computers are refused, see
  [SECURITY.md](https://github.com/I2PM/alps.python.api/blob/main/SECURITY.md).

## Canonical form, content hash and command line

`RdfFormat.CANONICAL_TURTLE` is Turtle written the same way, byte for byte, by every PASS library (Java, Python,
TypeScript, C#, Rust): one statement per line, sorted, with fixed prefixes and blank node names computed from their
content. It is made for git: a change to a model is a change of single lines, and merges rarely conflict for no
reason. Reading it is reading Turtle. `save_as` and `save()` write `.ttl` files in it (see
[below](#files-and-other-places)); `doc.save(path)` writes ordinary Turtle, unless you name the format.
`doc.content_hash()` is the lowercase hexadecimal SHA-256 of that form (links in both directions): equal documents
have equal hashes, whatever file format and statement order they were loaded from, and any change of a statement
changes it.

```python
from alps_api import RdfFormat

doc.save("model.ttl", RdfFormat.CANONICAL_TURTLE)
print(doc.content_hash())
```

The canonical form needs the blank nodes to form trees (each one the object of at most one statement, none reaching
itself), as OWL restrictions and lists do, and language tags that Turtle can write (`[a-zA-Z]+(-[a-zA-Z0-9]+)*`;
RDF/XML may hold others, such as `en_US`); for other documents `content_hash()` and saving in this form raise
`ValueError`. The rules are in the conformance suite's FORMAT.md (`canonical.ttl`).

On the command line (`alps ...` or `python -m alps_api ...`):

```text
convert IN OUT [--format F] [--links-as-stated]
    Converts a PASS model. F is rdfxml, turtle, canonical, ntriples or jsonld; without --format the
    format comes from OUT's extension (.owl .rdf .xml .ttl .nt .jsonld .json). OUT "-" writes to the
    console (then --format is needed). canonical is the Turtle form for git, the same in all PASS
    libraries.
hash FILE...
    Prints each file's content hash (SHA-256 of its canonical form) and its name.
merge BASE OURS THEIRS [--output OUT] [--path P] [--format F]
    Merges OURS and THEIRS, two edits of BASE, and writes the result to OURS (or OUT). P is the
    file's real name, to tell the formats of files without extension (git's merge driver:
    merge %O %A %B --path %P). The result is written as F, else in the format of P's, OUT's or
    OURS's extension, where .ttl means canonical Turtle. An empty file is a model without statements.
    Conflicts are listed on stderr and, in Turtle, as comments at the top of the file.
    Exit code 0: merged without conflicts; 1: conflicts (the result is still written) or an error.
```

The exit code is 0 on success, 1 if a file could not be read or written (with `Error: ...` on stderr) or a merge
has conflicts, and 2 for wrong arguments.

### Files, and other places

`PassDocument.open` opens a model from the place where it is stored, and `save()` writes it back there:

```python
doc = PassDocument.open("order.ttl")     # a file path or file: URI, e.g. from a configuration file
# ... edit ...
doc.save()
```

`save()` never overwrites the work of others. If the stored model has changed since it was opened, it writes nothing
and raises a `ConcurrentChangeError`; `merge_with_stored()` then combines both versions (see
[below](#merging-models-and-git)):

```python
from alps_api import ConcurrentChangeError

try:
    doc.save()
except ConcurrentChangeError:
    r = doc.merge_with_stored()          # my changes + what is stored now
    if r.clean:
        r.merged.save()                  # otherwise look at r.conflicts first
```

Without changes (`has_unsaved_changes`), `save()` leaves the file alone. `.ttl` files are written in canonical Turtle,
the form made for git; `FileLocation(path, fmt)` names the format, whatever the extension. `doc.save_as(path)` moves a
document to another place, replacing what is there; `doc.save(path)` writes a copy. For files, the check and the
writing are two steps, so a change in the very moment between them goes unnoticed.

#### On a server

The location can also be the address of a model on a server; nothing else in the program changes:

```python
doc = PassDocument.open("https://server/dataset/data?graph=http%3A%2F%2Fexample.org%2Forder")
```

This is a named graph of a triple store that speaks the SPARQL 1.1 Graph Store Protocol, such as
[Apache Jena Fuseki](https://jena.apache.org/documentation/fuseki2/) or [Oxigraph](https://github.com/oxigraph/oxigraph)
(both are tested). `HttpLocation.graph` builds the address, and takes a login if the server wants one:

```python
from alps_api import Credentials, HttpLocation

order = HttpLocation.graph("https://server/dataset/data", "http://example.org/order",
                           credentials=Credentials.basic(user, password))   # or Credentials.bearer(token)
doc = PassDocument.open(order)
```

Any other web address of a model file works too, `HttpLocation(address)`; saving needs a server that accepts `PUT`
there. A missing model raises `FileNotFoundError`, as for files; other problems with the server or the network raise an
`OSError` that explains them.

- **Changes of others** are noticed as with files: the library compares the model's content before writing. If the
  server sends an `ETag`, the write is bound to exactly that state; Fuseki and Oxigraph send none, so a change in the
  very moment between the check and the writing goes unnoticed.
- **Logins** are sent over HTTPS only, or to your own computer, and never to another address the server points to. They
  do not belong into the address. `credentials` can also be a function that returns the `Authorization` header, to ask
  the user or renew a token. `allow_plain_http=True` sends them without encryption, for a network you trust.
- **Values** may come back written differently: Fuseki's database and Oxigraph store `007` as `7`; Oxigraph also stores
  `PT0H30M` as `PT30M` and `xsd:positiveInteger` as `xsd:integer`. The library does not take that for a change.

Other kinds of storage, such as a database, are added by implementing `ModelLocation`: a name, a format, and methods
that read and write a model as bytes with a revision. The rest of the program stays the same.

### Merging models, and git

`PassMerge.three_way(base, ours, theirs)` combines two edits of one model: what either side added or removed is
added or removed, compared statement by statement (the direction of a link, the file format and the statement order
do not matter). Where the edits collide, it reports conflicts:

- `VALUE`: both sides changed a value that can only have one, differently (a label in one language, a transition's
  target, a behavior's initial state, a duration, ...);
- `DELETED`: one side deleted an element the other side changed;
- `INVALID`: the merged model has a validation error neither side had.

```python
from alps_api import PassMerge, RdfFormat

r = PassMerge.three_way(base, ours, theirs)
for conflict in r.conflicts:          # VALUE <...#Customer> <...#hasModelComponentLabel> @en | base: ... | ours: ...
    print(conflict.kind.name, conflict.text)
r.merged.save("model.ttl", RdfFormat.CANONICAL_TURTLE)
```

The `merge` command makes this git's merge driver for PASS models. Keep the models in canonical Turtle (`.ttl`) and
tell git about the driver:

```sh
# .gitattributes in the repository
*.ttl text eol=lf merge=pass

# once per clone (or with --global, once per computer)
git config merge.pass.name "PASS model merge"
git config merge.pass.driver "alps merge %O %A %B --path %P"     # or: python -m alps_api merge ...
```

Git must find the command: if the library is in a virtual environment, write its full path, with `/` also on Windows
(such as `C:/pass/.venv/Scripts/alps.exe`).

`git merge` and `git pull` then merge models statement by statement. With conflicts, git marks the file as
conflicted; the file holds the merged model with both values and lists the conflicts in comments at the top. Fix it in
any tool, save, and `git add` it. Merge buttons on GitHub or GitLab do not run merge drivers: merge such branches
locally. The rules are specified in alps.conformance's
[FORMAT.md](https://github.com/I2PM/alps.conformance/blob/main/FORMAT.md), the same in every PASS library.

## SiSi: model check and simulation

`alps_api.sisi` is a port of the SiSi (SimpleSim) model check and time/chance simulation of the ALPS Visio add-in,
following the Java port (alps-sisi 1.2.0) step by step. For each subject it computes the time of one run of its
behavior including waiting for messages from others, waiting and billed times, costs, the chances to reach each end
state, value stream (VSM) times and times per element category, and it reports the modelling problems it finds.

```python
from alps_api import sisi

result = sisi.run(doc.process_models[0])          # or sisi.run(model, sisi.SiSiSettings(max_recursion_depth=6))
print(result.report())
shop = result.subject("Shop")
print(shop.active_duration.mean, shop.active_duration.known, shop.end_state_chances)
open("report.html", "w", encoding="utf-8").write(sisi.reports.html(result, "SiSi"))
```

On the command line: `alps-sisi model.owl [--depth N] [--weighted-min-max] [--validate] [--html file] [--csv
folder]` (or `python -m alps_api.sisi ...`).

### The model check

`sisi.model_check(model)` is SiSi with the settings of the add-in's Model Check button (depth 2, 1 sigma, absolute
min/max, warning below 90%), reporting only its findings, sorted into the add-in's sections: *construction* (found
while building the paths: the structure is broken; fix these first), *additional* (the communication between the
subjects: responses, triggers, guards) and *runtime chance* (chances of paths and end states). Every finding has
its `section`; `findings.csv` starts with it; a finding found again later keeps its first section and is listed
once.

```python
check = sisi.model_check(model)                                  # depth 2, SiSi only
check.construction_problems                                      # also additional_problems, runtime_chance_problems
check.findings_of(sisi.Section.RUNTIME_CHANCE)
check = sisi.model_check(model, sisi.ModelCheckOptions().with_depth(1).with_validation())
print(check)                                                     # text with advice what to do next
print(check.to_json())                                           # the same for programs and agents
```

With `with_validation()` the ontology validation runs first; with validation errors SiSi does not run
(`simulating_despite_validation_errors()` runs it anyway). A validation of the unchanged document is reused:
`doc.validate()` returns its last report while `doc.revision` is unchanged and the checks are the same, and
`doc.current_validation` gives it. `revision` counts every change made through the element views; rdflib reports no
changes, so a direct change of `doc.raw_graph` is noticed only if it changes the number of statements. The JSON is
written, not serialized, and is the same text as the Java port's (FORMAT.md of alps.conformance). On the command
line: `alps-sisi model.owl --check [--depth N] [--validate] [--json]`.

SiSi logs to the logger `alps_api.sisi`: a summary of every run (and of the model check's validation) at INFO;
subjects, findings and iterations at DEBUG. Validation and its reuse are logged at DEBUG to `alps_api`.

The results are identical to the Java port's: the conformance suite holds alps-sisi's tables (subjects, end
states, findings) and model check JSON for every model, and `tools/compare_with_java.py` (below) compares them on
any other folder of models. The 22 models the ported unit tests build (choice segments, extensions, guards,
interface responses, timeouts, categories) gave the same tables too. To get there, the port reproduces the Java operations whose
results differ in Python: number formatting and rounding, `Double.parseDouble`, Java's whitespace rules, `Math.max`
with NaN, and `DoubleStream.sum`'s compensated summation. On Example5 the results also match what Visio SiSi saved in
the drawing.

## Verification: does a model keep its specification?

`alps_api.verification` checks whether a model keeps the rules of the abstract model it implements: which subjects,
messages and states must be there, and what must come before or after what. It is **experimental**, the counterpart of the
Java module alps-verification 0.1.0-SNAPSHOT, and may still change with it.

```python
from alps_api import PassDocument, verification

spec = verification.choose(PassDocument.load("specification.owl"))      # with several models: choose(doc, "name")
impl = verification.choose(PassDocument.load("implementation.owl"))
report = verification.verify(spec, impl)                                # also mode=verification.Mode.STRICT
print(report)                                                           # or report.to_json()
for finding in report.findings_of(verification.Severity.ERROR):
    print(finding.rule, finding.message, finding.path)                  # path: an example run
```

What implements what is taken only from `abstract-pass-ont:implements`, messages from `rdfs:subClassOf`.
`verification.verify_all` checks against several specifications, which may implement each other. All extension layers of a
model apply together; `without_layers` leaves some out. The result is *valid*, *not valid* or *not fully checked*, if the
model uses something that is not supported yet.

On the command line: `alps-verification specification.owl [further specifications] implementation.owl [--spec-model name]
[--impl-model name] [--without-layer name] [--strict] [--json]` (or `python -m alps_api.verification ...`). The exit code
is 0 for valid, 1 for not valid, 3 for not fully checked, and 2 for wrong arguments or an unreadable file.

The reports are the same as the Java module's, checked with the shared cases in `verification/cases` of the conformance
suite.

## Design

| Module | Purpose |
|---|---|
| `alps_api.document` | `PassDocument`: loading, the raw and the inferred graph, element lookup, saving |
| `alps_api.location` | `ModelLocation`, `FileLocation`: where a model is stored |
| `alps_api.http_location` | `HttpLocation`, `Credentials`: models on a server |
| `alps_api.merge` | `PassMerge`: the three-way merge |
| `alps_api.cli` | The command `alps` |
| `alps_api.elements` | The typed views and the kinds |
| `alps_api.vocab` | `StandardPass`, `Alps`: generated from the ontology files |
| `alps_api.issues` | Formats, options, load issues and errors |
| `alps_api.validation` | `ValidationOptions`, `ValidationReport`, `ValidationIssue`, `Check`, `Severity` |
| `alps_api.snapshot` | `ProcessSnapshot` and its element snapshots |
| `alps_api.sisi` | SiSi: `run`, `model_check`, `SiSiSettings`, the results and `reports` (experimental) |
| `alps_api.verification` | `verify`, `verify_all`, `choose`, `Mode`, the report and its findings (experimental) |
| `alps_api._canonical`, `_inference`, `_validator`, `_http`, `_iri_repair`, `_iri_split`, `_java_charsets`, `_lang_tags`, `_jsonld_repair`, `_limits`, `_literal_check`, `_literal_lines`, `_recursion` | Internal |

As in Java, the graph is the single source of truth (`doc.raw_graph` holds exactly the document's statements,
`doc.graph` adds the inferences) and element objects are thin views on it. The inference is the Java library's rule
set (subclasses, sub-properties, inverses), materialized in Python; no general OWL reasoner is needed. Owlready2 was
not used because it keeps its own store and rewrites files, so it could not keep unknown data and invalid IRIs as
they are.

## Same results as alps.java.api

The libraries share a conformance suite, [alps.conformance](https://github.com/I2PM/alps.conformance): test models,
editing scenarios, and the results the reference (alps.java.api with alps-sisi) gives for them, namely how each
model reads, its load issues, validation findings, snapshot, SiSi tables and model check JSON, its canonical form
and content hash, the statements each scenario saves, and the result and conflicts of each three-way merge. `tests/test_conformance.py` checks Python against all of it. It finds the suite through the
environment variable `ALPS_CONFORMANCE` or next to this project (`../alps.conformance`), and skips without it.

To compare any folder of models with the reference, for example real models that are not part of the suite:

```sh
python tools/compare_with_java.py --suite ../alps.conformance --java-api alps-java-api-1.2.0-all.jar \
    --sisi alps-sisi-1.2.0.jar path/to/models
```

On 2026-12-24 all 30 real models compared (the Visio add-in's test models, the reference processes, Text-to-PASS
output) gave the same results in both libraries, including which files cannot be read.

The rules that are easy to get wrong on another platform are written down in the suite's FORMAT.md and followed
here: the Java library's number formats, whitespace and duration limits, the order of findings (ties by message,
strings compared by UTF-16 code units), IRIs split into namespace and local name as Jena does, the character
sets of RDF/XML files decoded as Java does (tables generated from Java by `tools/JavaCharsets.java`), language tags
in Jena's case, and labels chosen by sorted language tag.

Known differences, where Python cannot do what Java does:

- `TransitionSnapshot.timeout_duration` is a `timedelta`, which holds at most 999,999,999 days. For a longer timeout
  (which Java's `Duration` still holds) it gives `None`, as it does where Java's `Duration.parse` fails as well; the
  timeout itself stays readable as written (`timeout`).
- Saving as RDF/XML refuses what Jena's writer refuses: properties that do not end in an XML name, namespaces
  that are not valid URNs or HTTP IRIs, and IRIs or literals with characters XML 1.0 does not allow (U+0000–U+0008,
  U+000B, U+000C, U+000E–U+001F, U+FFFE, U+FFFF). Jena checks more IRI rules there (jena-iri3986); Python checks these.
- `PassDocument.revision` counts the changes made through the element views. rdflib reports no changes, so a direct
  change of `doc.raw_graph` is noticed only if it changes the number of statements; Java counts every change.

## Development

```sh
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # .venv/bin/python on Linux and macOS
.venv/Scripts/python -m pytest
```

Real models: set `ALPS_REAL_MODELS` to one or more folders (separated by `;` on Windows, `:` elsewhere) and run
`pytest tests/test_real_models.py`. After replacing an ontology file, run `python tools/generate_vocab.py`.

Requires Python 3.10 or later (developed with 3.14).

## Related projects

- [alps.java.api](https://github.com/I2PM/alps.java.api), the Java library this one follows (same features and
  results, including SiSi)
- [alps.conformance](https://github.com/I2PM/alps.conformance), the shared conformance suite: models, editing
  scenarios and the reference's results for them, which every PASS library must reproduce exactly
- [Standard PASS ontology](https://github.com/I2PM/Standard-PASS-Ontology)
- [ALPS_ONT](https://github.com/MatthesElstermann/ALPS_ONT), the Abstract Layered PASS ontology
- The other counterparts with the same features and results, all version 1.2.0:
  [alps.typescript.api](https://github.com/I2PM/alps.typescript.api) (TypeScript, Node.js and browsers),
  [alps.net.api](https://github.com/I2PM/alps.net.api) (.NET) and
  [alps.rust.api](https://github.com/I2PM/alps.rust.api) (Rust)

## License

MIT, see [LICENSE](https://github.com/I2PM/alps.python.api/blob/main/LICENSE).
