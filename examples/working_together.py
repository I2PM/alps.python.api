"""The program of docs/WORKING_TOGETHER.md, complete. Run it with a folder for its files (default: the current folder):

    python examples/working_together.py [folder]

The parts between the "# [name]" and "# [/name]" lines are shown in the tutorial; a test checks that they match.
"""

import sys
from pathlib import Path

from alps_api import (ConcurrentChangeError, Credentials, HttpLocation, PassDocument, StateKind, Subject,
                      SubjectBehavior, Transition)


def main(folder: Path) -> None:
    file = folder / "order-process.ttl"

    # [setup]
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
    # [/setup]

    # [open]
    anna = PassDocument.open(file)
    ben = PassDocument.open(file)

    ben.element_by_id("Customer", Subject).set_label("Kunde", "de")
    ben.save()
    print("Ben: saved")
    # [/open]

    # [conflict]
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
    # [/conflict]

    # [merge]
    merge = anna.merge_with_stored()
    print(f"Anna: merged, conflicts: {len(merge.conflicts)}")
    anna = merge.merged
    anna.save()

    now = PassDocument.open(file)
    print(f"labels: [{', '.join(now.element_by_id('Customer', Subject).labels.values())}]")
    print(f"states: [{', '.join(s.id for s in now.element_by_id('SBD_Customer', SubjectBehavior).states)}]")
    # [/merge]

    # [collision]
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
    # [/collision]

    # [hash]
    anna.save(folder / "order-process.owl")
    copy = PassDocument.load(folder / "order-process.owl")
    print(f"same content: {str(copy.content_hash() == anna.content_hash()).lower()}")
    # [/hash]


def on_a_server(doc: PassDocument, user: str, password: str) -> None:
    """Shown in the tutorial, but not run: it needs a server."""
    # [server]
    location = HttpLocation.graph("https://example.org/models/data", "http://example.org/order",
                                  credentials=Credentials.basic(user, password))
    doc.save_as(location)                    # put the model there
    shared = PassDocument.open(location)     # and from now on work as with a file
    shared.save()
    # [/server]


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "."))
