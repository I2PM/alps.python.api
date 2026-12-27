"""The program of docs/GETTING_STARTED.md, complete. Run it with a folder for its files (default: the current folder):

    python examples/getting_started.py [folder]

The parts between the "# [name]" and "# [/name]" lines are shown in the tutorial; a test checks that they match.
"""

import sys
from pathlib import Path

from alps_api import PassDocument, StateKind, Subject, SubjectBehavior, Transition


def main(folder: Path) -> None:
    # [create]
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
    # [/create]

    # [behaviors]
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
    # [/behaviors]

    # [save]
    doc.save(folder / "order-process.owl")      # RDF/XML, as the PASS tools write it
    doc.save(folder / "order-process.ttl")      # the same model in Turtle
    # [/save]

    # [read]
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
    # [/read]

    # [find]
    found = loaded.element_by_id("Customer", Subject)
    for language, text in found.labels.items():
        print(f"{language}: {text}")
    for exchange in loaded.process_models[0].message_exchanges:
        print(f"{exchange.message_type.label} from {exchange.sender.label} to {exchange.receiver.label}")
    # [/find]

    # [validate]
    shop_sbd = loaded.element_by_id("SBD_Shop", SubjectBehavior)
    check_stock = shop_sbd.create_state("CheckStock", StateKind.DO)   # not connected yet
    report = loaded.validate()
    print(f"conforms: {str(report.conforms).lower()}")
    for issue in report.issues:
        print(f"{issue.severity.name} {issue.rule}: {issue.message}")
    # [/validate]

    # [fix]
    order_received = loaded.element_by_id("OrderReceived", Transition)
    send_delivery_state = order_received.target
    order_received.target = check_stock
    shop_sbd.create_transition("StockChecked", check_stock, send_delivery_state)
    report = loaded.validate()
    print(f"conforms: {str(report.conforms).lower()}, issues: {len(report.issues)}")
    loaded.save()      # back to the file it was opened from
    # [/fix]

    # [snapshot]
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
    # [/snapshot]


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
