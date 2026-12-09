import net.i2pm.alps.api.*;

import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Optional;
import java.util.OptionalInt;

/**
 * Writes the canonical summary of a model as read by alps.java.api, for comparison with alps.python.api
 * (tests/model_summary.py writes the same format). Run with the library's all-in-one jar:
 *
 * <pre>java -cp alps-java-api-1.1.0-all.jar tools/JavaSummary.java model.owl</pre>
 */
public class JavaSummary {

    /** One file: the summary on stdout. An output folder and files: one {@code <file name>.txt} per file there. */
    public static void main(String[] args) throws Exception {
        if (args.length == 1) {
            System.out.print(summarize(PassDocument.load(Path.of(args[0]))));
            return;
        }
        Path outDir = Path.of(args[0]);
        java.nio.file.Files.createDirectories(outDir);
        for (int i = 1; i < args.length; i++) {
            Path file = Path.of(args[i]);
            String text;
            try {
                text = summarize(PassDocument.load(file));
            } catch (Exception e) {
                text = "ERROR " + e.getClass().getSimpleName() + "\n";
            }
            java.nio.file.Files.writeString(outDir.resolve(file.getFileName() + ".txt"), text);
        }
    }

    static String summarize(PassDocument doc) {
        List<String> out = new ArrayList<>();
        for (PassProcessModel m : sorted(doc.processModels())) {
            out.add("model " + m.iri() + label(m));
            for (ModelLayer l : sorted(m.layers())) {
                out.add("  layer " + l.iri() + " kind=" + l.kind() + " priority=" + num(l.priority())
                        + " extends=" + iris(l.extendedLayers()));
            }
            for (Subject s : sorted(m.subjects())) {
                out.add("  subject " + s.iri() + label(s) + " kind=" + s.kind() + " start=" + s.isStartSubject()
                        + " extends=" + iri(s.extendedSubject()) + " max=" + num(s.maximumInstances()));
                for (SubjectBehavior b : sorted(s.behaviors())) {
                    out.add("    behavior " + b.iri() + " kind=" + b.kind() + " initial=" + iri(b.initialState())
                            + " ends=" + iris(b.endStates()));
                    for (State st : sorted(b.states())) {
                        out.add("      state " + st.iri() + label(st) + " kind=" + st.kind() + " initial="
                                + st.isInitialState() + " end=" + st.isEndState() + " out="
                                + iris(st.outgoingTransitions()));
                    }
                    for (Transition t : sorted(b.transitions())) {
                        out.add("      transition " + t.iri() + " kind=" + t.kind() + " alps=" + t.alpsType()
                                + " source=" + iri(t.source()) + " target=" + iri(t.target()) + " condition="
                                + t.condition().map(c -> c.kind().toString()).orElse("-") + " message="
                                + iri(t.messageType()) + " partner=" + iri(t.partner()) + " timeout="
                                + t.timeout().orElse("-"));
                    }
                }
            }
            for (MessageSpecification ms : sorted(m.messageSpecifications())) {
                out.add("  message " + ms.iri() + label(ms));
            }
            for (MessageExchange x : sorted(m.messageExchanges())) {
                out.add("  exchange " + x.iri() + " sender=" + iri(x.sender()) + " receiver=" + iri(x.receiver())
                        + " message=" + iri(x.messageType()));
            }
        }
        for (ValidationIssue i : doc.validate().issues()) {
            out.add("issue " + i.severity() + " " + i.rule() + " " + i.elementIri() + " | "
                    + i.message().replace("\n", " "));
        }
        return String.join("\n", out) + "\n";
    }

    static <T extends PassElement> List<T> sorted(List<T> list) {
        return list.stream().sorted(Comparator.comparing(PassElement::iri)).toList();
    }

    static String label(PassElement e) {
        return e.label().map(l -> " \"" + l.replace("\n", " ") + "\"").orElse("");
    }

    static String iri(Optional<? extends PassElement> e) {
        return e.map(PassElement::iri).orElse("-");
    }

    static String iris(List<? extends PassElement> list) {
        return "[" + String.join(",", list.stream().map(PassElement::iri).sorted().toList()) + "]";
    }

    static String num(OptionalInt n) {
        return n.isPresent() ? String.valueOf(n.getAsInt()) : "-";
    }
}
