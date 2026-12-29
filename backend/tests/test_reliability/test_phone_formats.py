import pytest

from app.core.utils.phone import normalize_phone


@pytest.mark.parametrize("raw, expected", [
    ("+33600000000", "+33600000000"),
    ("+33 6 00 00 00 00", "+33600000000"),  # l'exemple affiche dans le formulaire
    ("06 12 34 56 78", "+33612345678"),
    ("06.12.34.56.78", "+33612345678"),
    ("0692 12 34 56", "+262692123456"),
    ("0262-12-34-56", "+262262123456"),
    ("0639 12 34 56", "+262639123456"),
    ("0690123456", "+590690123456"),
    ("0033 6 12 34 56 78", "+33612345678"),
    ("+33 (0)6 12 34 56 78", "+33612345678"),
    ("+262 0692 12 34 56", "+262692123456"),
    ("+32 470 12 34 56", "+32470123456"),
    ("‪+262 692 12 34 56‬", "+262692123456"),
])
def test_usual_writings_are_accepted(raw, expected):
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("raw", ["", "bonjour", "0612", "612345678", "+0612345678", "06 12 34 56 78 90"])
def test_wrong_numbers_are_refused(raw):
    with pytest.raises(ValueError):
        normalize_phone(raw)


@pytest.mark.asyncio
async def test_form_accepts_a_local_number_and_stores_it_international(db, http, make):
    calendar = await make.calendar(await make.owner())
    contact = {"first_name": "Ada", "last_name": "Lovelace", "email": "ada@example.com", "answers": []}
    response = await http.post(f"/api/book/{calendar.slug}/qualify", json={**contact, "phone": "0692 12 34 56"})
    assert response.status_code == 200, response.text
    assert response.json()["qualified"] is True
    assert await db.fetchval("SELECT phone FROM leads") == "+262692123456"

    refused = await http.post(f"/api/book/{calendar.slug}/qualify", json={**contact, "phone": "0612"})
    assert refused.status_code == 422
    assert refused.json()["detail"][0]["loc"] == ["body", "phone"]
