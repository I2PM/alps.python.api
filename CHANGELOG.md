# Changelog

## Unreleased

Added:

- `alps_api.verification` and the command `alps-verification` check whether a model keeps the rules of the abstract model
  (specification) it implements, also against several specifications and with extension layers left out. It is the
  counterpart of the Java module alps-verification 0.1.0-SNAPSHOT, gives the same reports, and is experimental like it:
  its rules and its API may still change.
- The ALPS ontology has the property `additionalGuardsAllowed` (true or false, default true) for states, behaviors and
  subjects: with false, a specification forbids an implementing model to add guards that can interrupt them. The
  constant is `Alps.additionalGuardsAllowed` (in `alps_api.vocab`).
- The bundled ALPS ontology is version 0.9.1 (so far 0.9.0): `implements` also for messages, POL states and POL
  transitions; deadline timer transitions and time values determined at runtime; `hasInactiveGuardTriggerHandling` for guards of
  individual states. The new terms are constants; there are no typed accessors for them yet.
- Validation rule `ignored-number`: a warning when a priority number, a maximum number of instances or a bound of a multi
  send or receive has a value that is not read as a number (such as `1.0` or `many`), so that it does not get lost
  unnoticed. `*` for an unlimited maximum or upper bound is fine.

Changed:

- The descriptions of the trigger transitions in the ALPS ontology no longer say that the origin must come before the
  target; that is the meaning of the precedence transitions, which are no longer called weaker than a trigger.
- Models with mistakes are read the same way in all PASS libraries (FORMAT.md of alps.conformance, "Faulty elements"):
  - An element with two unrelated types is read as the one that contains the other: process model, layer, subject, behavior,
    state, transition, condition, message exchange, message, in this order.
  - Of several values of a property only literals count, and the smallest text wins.
  - A number is an optional sign and the digits 0-9, within 32 bits.

  New here is only the rule for numbers: so far this library also read `1_000`, digits of other scripts and numbers beyond
  32 bits. Texts with characters above U+FFFF are also ordered as in the other libraries.

Fixed:

- A behavior that is listed both in an extension and in the subject it extends (as the Visio add-in writes it, for tools
  that only know standard PASS) belongs to the extension. So far `behavior.subject` gave whichever subject came first by
  IRI. The extended subject still lists the behavior; validation, `matching_sends`/`matching_receives` and `set_message`
  accept both subjects.
- SiSi notes guard behaviors that belong to a subject directly, as in standard PASS without layers, and warns that the
  calculated times are debatable then, as it does for guard extensions.
- SiSi no longer reports a message as never sent or received in the SBD if an extension sorted after its subject, or a
  guard, a macro or a further behavior of the subject itself sends or receives it.

## 1.2.0 (2026-12-27)

Several people can work on one model now: models are opened from files or servers and saved back without overwriting
the changes of others, merged, and kept in git. Released together with the libraries for Java, TypeScript, .NET and
Rust, which give the same results.

New:

- `PassDocument.open(location)` opens a model from where it is stored and `doc.save()` writes it back, but never over a
  change by someone else (`ConcurrentChangeError`); `doc.merge_with_stored()` combines both versions,
  `doc.save_as(location)` moves the document, `doc.location` and `doc.has_unsaved_changes` tell its state.
  `ModelLocation` stands for the place: files (`FileLocation`), servers (`HttpLocation`), or own kinds of storage by
  implementing it.
- Models on a server: `PassDocument.open("https://...")` works with triple stores that speak the SPARQL 1.1 Graph Store
  Protocol (tested with Apache Jena Fuseki and Oxigraph) and with model files at any web address. `HttpLocation` takes
  `Credentials` for servers with a login. It uses the standard library only.
- `PassMerge.three_way(base, ours, theirs)`, a three-way merge of PASS models that reports conflicts (`VALUE`,
  `DELETED`, `INVALID`).
- `RdfFormat.CANONICAL_TURTLE`, a Turtle form for git that every PASS library writes byte for byte the same: one
  statement per line, sorted, fixed prefixes, blank node names computed from their content (alps.conformance FORMAT.md,
  `canonical.ttl`). `save_as` and `save()` write `.ttl` files in it; `doc.save(path)` writes ordinary Turtle unless the
  format is named: `doc.save(path, RdfFormat.CANONICAL_TURTLE)`. A document whose blank nodes do not form trees, or
  with a language tag that Turtle cannot write (such as `en_US` from RDF/XML), cannot be written in this form
  (`ValueError`); other formats still work.
- `doc.content_hash()`, the lowercase hexadecimal SHA-256 of the canonical form with links in both directions: the same
  for equal documents in every library and file format.
- A command line, `alps` (also `python -m alps_api`): `convert` between all formats, `hash`, and `merge`, which works as
  git's merge driver (see the README). Commands, usage text and exit codes are those of alps.java.api.
- `doc.element_by_id(id, Subject)` finds an element of a given kind by its ID; a type checker sees `Subject | None`.
- A `priority` setter on behaviors and transitions.
- Three tutorials: [Getting started](docs/GETTING_STARTED.md), [Working together](docs/WORKING_TOGETHER.md) and
  [Checking and simulating](docs/CHECK_AND_SIMULATE.md). Tests keep their code and output up to date.

Changed:

- New layers and behaviors get a priority number, as the PASS tools write it: layers 1, 2, ... in the order they are
  created in a process model (the highest existing number + 1), behaviors 1. Validation no longer reports
  `layer-priority` and `behavior-priority` for models built with the library.
- Saving as RDF/XML is refused, as by Jena, if an IRI or literal holds a character XML 1.0 does not allow
  (U+0000–U+0008, U+000B, U+000C, U+000E–U+001F, U+FFFE, U+FFFF); such files are not well-formed XML. The other
  formats still write them.
- Lists of elements are sorted by IRI comparing UTF-16 code units, as in Java and the other PASS libraries; they were
  sorted by code points, which differs only for IRIs with characters above U+FFFF. `element_by_id` picks the same
  element as Java when several share an ID.

Fixed:

- `set_value` keeps a typed value as given, as loading and the other PASS libraries do; rdflib turned `007` into `7`
  and `PT0H30M` into `PT30M`.

Security (see [SECURITY.md](SECURITY.md); the same in all PASS libraries):

- JSON-LD that refers to an external context is refused by default, because loading it contacts an address the document
  chooses. `allow_remote_contexts=True` (for `load`, `loads` and `open`) allows it.
- Limits for files made to do harm: how much XML entities may add, how deep a document may be nested, and how many path
  steps SiSi calculates (`SiSiSettings.max_path_steps`). References to external or undefined XML entities make a
  document unreadable; they used to be left out silently.
- Broken JSON-LD raises `UnreadableDocumentError` like other unreadable files; it was a `JSONDecodeError`, or a
  `RecursionError` for deep nesting.
- Fix: the canonical form and the content hash ran out of stack for blank nodes nested hundreds of levels deep.
- Fix: loading took minutes for files with tens of thousands of different invalid IRIs or RDF prefixes, or with deeply
  nested HTML in a value.
- Fix: SiSi ran out of stack for subjects that extend each other in a circle.
- SiSi can run in several threads at the same time; the end of one run could lower the recursion limit of another.
- SiSi's CSV files: texts that a spreadsheet would run as a formula start with an apostrophe.

## 1.1.1 (2026-12-16)

- Fix: saving with links in both directions (the default) now also writes the reverse of a link's super-property,
  as alps.java.api does: `s containsBehavior b` also gives `b belongsTo s`, `x hasSender s` also gives
  `s hasMessageExchange x`. Files saved by 1.1.0 lacked these statements (reading was not affected). Found by the
  conformance suite.
- SiSi model check, as in alps-sisi: `sisi.model_check(model, options)` with `ModelCheckOptions` (depth 1-5,
  optionally the validation first) and `ModelCheckReport` (findings by section, advice, text and JSON); every
  `Finding` has a `section` (`Section.CONSTRUCTION`, `ADDITIONAL`, `RUNTIME_CHANCE`), findings are listed once,
  `findings.csv` starts with the section; `SiSiSettings.model_check()`; CLI `--check [--depth N] [--validate]
  [--json]`. Logging to `alps_api.sisi`.
- `PassDocument.revision` and `current_validation`; `validate()` reuses its last report while the document is
  unchanged and the checks are the same.
- Fix: the line of an invalid literal in JSON-LD whose IRIs were repaired is now its line in the file, as in
  alps.java.api (it was line 1). Found by the conformance suite.
- Durations as in alps.java.api: duration literals with more than 2,147,483,647 years, months, days, hours or minutes
  are reported as invalid (Jena's limit); white space around them means only spaces, tabs and line breaks. A timeout
  gives no `timeout_duration` where Java's `Duration.parse` leaves the range of a long of seconds, nor where a
  `timedelta` cannot hold it (beyond 999,999,999 days); such timeouts raised an `OverflowError` before.
- Fix: the line of an invalid literal (`LITERAL_INVALID`) is now the one alps.java.api names: in Turtle where the
  literal starts (a light token scan, escapes resolved), in RDF/XML where its element is closed (the XML parser's
  position); N-Triples and JSON-LD still search the text. The search found the value too early when it also stood
  in a comment, a longer string, an IRI or an attribute, and not at all when written with escapes or entities.
- Editing is fast for large models, as in alps.java.api 1.1.1: an added statement adds only what it entails, a
  removed one takes out only those of its conclusions that no remaining statement entails, instead of recomputing
  all inferences at almost every step. Building a model of 200 states took 104 s and deleting 200 states 42 s;
  1,000 states now take about 0.5 s to build and 0.7 s to delete. Results are unchanged.
- Validation findings that tie in severity, rule and element are ordered by their message, so the order is the same
  in all PASS libraries; strings compare by UTF-16 code units, as in Java.
- Fix: validation splits the IRIs of types and properties into namespace and local name as Jena does (the local
  name is the longest XML name at the end that starts with a letter or `_`). A type such as
  `standard-pass-ont#1Subject` or `standard-pass-ont#Fully%20Specified` is not in the PASS namespace, as in Java;
  1.1.0 reported it as an unknown class. Found by the conformance suite.
- Fix: the structure check (SHACL) keeps findings for every node that appears in the document's own statements,
  also as a predicate only, as in Java.
- Fix: RDF/XML is decoded exactly as Java decodes it, with tables generated from Java (`tools/JavaCharsets.java`)
  for 48 single-byte charsets and all names and aliases Java accepts (`ibm-850`, `koi8`, `x-MacRoman`, `TIS-620`,
  ...); bytes a charset does not assign become U+FFFD. A declared UTF-16 or UTF-32 without a byte order mark has
  Java's byte order. Every format is decoded the same way (byte order mark, else the XML declaration, else UTF-8),
  and malformed UTF-8 becomes U+FFFD instead of an error. RDF/XML with characters XML does not allow (such as the
  NUL characters of UTF-16 without a byte order mark) is unreadable, as in Java; it was read before. Checked
  against Java with one file per charset.
- Fix: any language tag is readable, as in Java (rdflib refused tags such as `en_US` or `123`), and tags are kept
  in Jena's case (`EN-us` becomes `en-US`, `zh-hant-tw` `zh-Hant-TW`, `DE-A-XYZ` `de-a-xyz`; a port of Jena's
  formatting, checked against Jena on 27,000 tags). In JSON-LD, values whose tag is not well-formed are dropped,
  as Jena's JSON-LD processor does. A base direction (`en--ltr`) is removed from the tag; another direction than
  `ltr` or `rtl` makes the document unreadable.
- Labels as in alps.java.api 1.1.1: `labels` is sorted by language tag; of several labels with the same tag, the
  smallest text; `label` is the first English one (`en` or `en-*`), else the untagged one, else the one with the
  first tag. Strings compare by UTF-16 code units. The same in snapshots.
- Fix: saving as RDF/XML refuses a document with a property that RDF/XML cannot hold, as Java does: one that does
  not end in an XML name as Jena splits it (`http://example.org/props/9`), or whose namespace Jena's writer
  refuses (a URN such as `urn:x-props:`). Element names are written with Jena's split; rdflib wrote
  `<ns1:max%20count>`, which no XML parser reads. Serialization errors are `ValueError`s starting with "Could not
  write the document as ...".
- The checks against alps.java.api now use the shared conformance suite
  ([alps.conformance](https://github.com/I2PM/alps.conformance)) instead of files of their own; GitHub Actions run
  the tests against it on Python 3.10 to 3.14. SiSi follows alps-sisi 1.1.1 (which is now versioned with
  alps.java.api).
- Package metadata: links to the issue tracker and the conformance suite.

## 1.1.0 (2026-12-09)

The first release: the Python counterpart of alps.java.api 1.1.0, built on rdflib. Its version follows Standard
PASS 1.1.0 and the Java library.

- Load and save RDF/XML, JSON-LD, Turtle and N-Triples; RDF/XML and JSON-LD are told apart by content.
- Typed views of process models, layers, subjects, behaviors, states, transitions, conditions, message
  specifications and message exchanges, with kinds (enums) for their variants.
- Reading through inference over the bundled Standard PASS 1.1.0 and ALPS 0.9.0 ontologies (class and property
  hierarchies, inverse properties), so links read from both ends.
- Editing that keeps the model consistent, and cascading delete; generic values, links and types by IRI.
- Saving writes links in both directions by default (`Links.AS_STATED` for exact output).
- Tolerant loading: invalid IRIs are repaired and reported (or refused in strict mode); values that do not match
  their datatype are kept and reported. rdflib's own normalization of values is switched off while loading.
- Validation (`doc.validate()`): structure (SHACL, with pySHACL), contradictions, link types, behaviors and
  interaction; switchable, and optionally run on load or save.
- Snapshots (`model.snapshot()`): immutable plain-Python copies for fast runtime use.
- `StandardPass` and `Alps`: the IRIs of all ontology terms.
- SiSi (`alps_api.sisi`, experimental): the model check and simulation of the ALPS Visio add-in, ported from the
  Java port alps-sisi 0.1.0, with CSV and HTML reports and the `alps-sisi` command.

Reading, validation, snapshots and SiSi give the Java library's results on all test and real models, and editing
writes the same statements (see "Same results as alps.java.api" in the README).
