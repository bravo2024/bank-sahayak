import pytest

from bank import slots


@pytest.mark.parametrize("text,expected", [
    ("haan", "yes"),
    ("yes please", "yes"),
    ("theek hai", "yes"),
    ("हाँ", "yes"),
    ("ஆம்", "yes"),
    ("nahi", "no"),
    ("no", "no"),
    ("haan nahi", "no"),
    ("ok wait no", "no"),
    ("not okay", "no"),
    ("रद्द कर दो", "no"),
    ("ruko", "no"),
    ("mat karo", "no"),
    ("வேண்டாம்", "no"),
    ("hmm", "unclear"),
    ("", "unclear"),
    ("haan lekin", "yes"),
    ("हान", "yes"),
    ("હા", "yes"),
    ("હા, નહીં", "no"),
    ("വേണ്ട", "no"),
    ("ಬೇಡ", "no"),
])
def test_consent(text, expected):
    assert slots.consent(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("55501234567", "55501234567"),
    ("mera customer id 55501234567 hai", "55501234567"),
    ("५५५०१२३४५६७", "55501234567"),
    ("five five five zero one two three four five six seven", "55501234567"),
    ("555 0123 4567", "55501234567"),
    ("12345", None),
    ("", None),
])
def test_customer_id(text, expected):
    assert slots.extract_customer_id(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("last four 4821", "4821"),
    ("last 4 digits 7310", "7310"),
    ("ending 1904", "1904"),
    ("char aath do ek", "4821"),
    ("4821", "4821"),
    ("no digits here", None),
    # voiced-slice transcripts: English digit words written in Devanagari by Prisma
    ("लास्ट फ़ोर फ़ोर एट टू वन", "4821"),
    ("last four four eight two one", "4821"),
    ("आखिरी चार चार आठ दो एक", "4821"),
    ("கடைசி நான்கு நான்கு எட்டு இரண்டு ஒன்று", "4821"),
])
def test_last4(text, expected):
    assert slots.extract_last4(text) == expected


@pytest.mark.parametrize("text,rupees", [
    ("12,000", 12000),
    ("₹12,000", 12000),
    ("12000", 12000),
    ("12k", 12000),
    ("12 hazar", 12000),
    ("barah hazaar", 12000),
    ("barah hazaar rupaye", 12000),
    ("gyarah hazaar do sau", 11200),
    ("dedh lakh", 150000),
    ("dedh lakh rupaye", 150000),
    ("sava do lakh", 225000),
    ("paune teen lakh", 275000),
    ("2.5 lakh", 250000),
    ("2.5 crore", 25000000),
    ("50k", 50000),
    ("pachpan hazaar", 55000),
    ("do lakh pachas hazaar", 250000),
    ("डेढ़ लाख", 150000),
    ("पचपन हज़ार", 55000),
    ("no amount here", None),
])
def test_amount(text, rupees):
    expected = None if rupees is None else rupees * 100
    assert slots.extract_amount_paise(text) == expected


def test_amount_ignores_ids_and_last4():
    s = slots.extract_slots("customer id 55501234567 last four 4821")
    assert s.get("customer_id") == "55501234567"
    assert s.get("last4") == "4821"
    assert "amount_paise" not in s


@pytest.mark.parametrize("text,expected", [
    ("pehla transaction", 1),
    ("doosra wala", 2),
    ("third one", 3),
    ("पहला", 1),
    ("none", None),
])
def test_ordinal(text, expected):
    assert slots.extract_ordinal(text) == expected


@pytest.mark.parametrize("text,expected", [
    ("callback morning", "morning"),
    ("subah call karo", "morning"),
    ("शाम को कॉल", "evening"),
    ("afternoon", "afternoon"),
    ("whenever", None),
])
def test_callback_slot(text, expected):
    assert slots.extract_callback_slot(text) == expected


def test_extract_slots_bundle():
    s = slots.extract_slots("maine 12,000 ka dispute karna hai pehle transaction ka, last four 4821")
    assert s["amount_paise"] == 1_200_000
    assert s["ordinal"] == 1
    assert s["last4"] == "4821"
