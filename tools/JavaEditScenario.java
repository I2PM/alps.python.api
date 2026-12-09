import net.i2pm.alps.api.*;

import java.nio.file.Path;
import java.time.Duration;

/**
 * Runs the editing scenario of tests/test_editing.py with alps.java.api and saves the results as N-Triples, so the
 * Python library can be checked against them (tests/expected/edit-*.nt). Run with the library's all-in-one jar:
 *
 * <pre>java -cp alps-java-api-1.1.0-all.jar tools/JavaEditScenario.java tests/expected tests/data/order-process.ttl</pre>
 */
public class JavaEditScenario {

    public static void main(String[] args) throws Exception {
        Path out = Path.of(args[0]);
        SaveOptions asStated = SaveOptions.defaults().linksAsStated();

        // 1. A model built from scratch with every create and set operation
        PassDocument doc = PassDocument.create("http://example.org/edit");
        PassProcessModel model = doc.createProcessModel("Model");
        ModelLayer layer = model.createLayer("Base", ModelLayer.Kind.BASE);
        layer.setPriority(1);
        Subject customer = layer.createSubject("Customer");
        Subject shop = layer.createSubject("Shop");
        Subject bank = layer.createSubject("Bank", Subject.Kind.INTERFACE);
        customer.setStartSubject(true);
        customer.setMaximumInstances(2);
        MessageSpecification order = layer.createMessageSpecification("Order");
        MessageSpecification invoice = layer.createMessageSpecification("Invoice");

        SubjectBehavior cb = customer.createBaseBehavior("SBD_Customer");
        State send = cb.createState("SendOrder", State.Kind.SEND);
        State wait = cb.createState("WaitInvoice", State.Kind.RECEIVE);
        State done = cb.createState("Done", State.Kind.DO);
        done.setEndState(true);
        cb.createTransition("T1", send, wait).setMessage(shop, order);
        Transition t2 = cb.createTransition("T2", wait, done);
        t2.setMessage(shop, invoice);
        cb.createTransition("T3", wait, done, Transition.Kind.TIME).setTimeout(Duration.ofHours(2).plusMinutes(30));

        SubjectBehavior sb = shop.createBaseBehavior("SBD_Shop");
        State receive = sb.createState("Receive", State.Kind.RECEIVE);
        State answer = sb.createState("Answer", State.Kind.SEND);
        State end = sb.createState("End", State.Kind.DO);
        end.setEndState(true);
        sb.createTransition("S1", receive, answer).setMessage(customer, order);
        sb.createTransition("S2", answer, end).setMessage(customer, invoice);

        customer.createBehavior("Guard_Customer", SubjectBehavior.Kind.GUARD);
        answer.setInitialState(true);
        receive.setInitialState(true);
        bank.setReferencedSubject(shop);
        MessageExchange extra = layer.createMessageExchange("Extra", customer, bank, order);
        extra.setReceiver(shop);

        State temp = cb.createState("Temp", State.Kind.DO);
        cb.createTransition("T4", done, temp);
        temp.delete();
        layer.createMessageSpecification("Unused").delete();
        done.setEndState(false);
        done.setEndState(true);
        t2.setTarget(done);
        doc.save(out.resolve("edit-created.nt"), asStated);

        // 2. Deleting a subject of a loaded model takes its behaviors and message exchanges
        PassDocument loaded = PassDocument.load(Path.of(args[1]));
        loaded.elementById("Shop").orElseThrow().delete();
        loaded.save(out.resolve("edit-deleted.nt"), asStated);
    }
}
