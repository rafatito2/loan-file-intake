"""Synthetic users and cases for tests and the demo (design report, Section 1.3). No real person or data."""
from intake import cases, config

ANA_CHAT = "chat-50760000412"   # synthetic WhatsApp chat of Ana Rodríguez, case L-0412
ANA_PHONE = "+507 6000-0412"
ROSA_CHAT = "chat-50760000413"  # synthetic WhatsApp chat of Rosa Castillo, case L-0413 (normal path)
ROSA_PHONE = "+507 6000-0413"

USERS = [
    ("asst-maria", "María (assistant)", "assistant"),
    ("asst-pedro", "Pedro (assistant, other cases)", "assistant"),
    ("anl-jorge", "Jorge (analyst)", "analyst"),
    ("mgr-elena", "Elena (manager)", "manager"),
    ("system:intake", "Intake service", "system"),
]


def load(conn):
    config.seed(conn)
    for u in USERS:
        cases.add_user(conn, *u)
    cases.create_case(conn, "asst-maria", "L-0412", "8-888-4412", "Ana Rodríguez", "private_sector",
                      chat=ANA_CHAT, assistant="asst-maria", analyst="anl-jorge")
    cases.create_case(conn, "asst-maria", "L-0413", "3-715-2290", "Rosa Castillo", "private_sector",
                      chat=ROSA_CHAT, assistant="asst-maria", analyst="anl-jorge")
    cases.create_case(conn, "asst-pedro", "L-0398", "4-123-567", "Carlos Méndez", "public_sector",
                      chat="chat-50760000398", assistant="asst-pedro", analyst="anl-jorge")
    return conn
