"""Numero de telephone saisi librement -> format international E.164."""

import re

_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
# Mobiles et fixes d'outre-mer ecrits en 0X : leur indicatif n'est pas +33.
_OVERSEAS = {
    "0262": "262", "0263": "262", "0269": "262", "0639": "262", "0692": "262", "0693": "262",
    "0590": "590", "0690": "590", "0691": "590",
    "0594": "594", "0694": "594",
    "0596": "596", "0696": "596", "0697": "596",
}


def normalize_phone(raw: str) -> str:
    """« 0692 12 34 56 » -> « +262692123456 ». Leve ValueError si ce n'est pas un numero."""
    # Espaces (insecables et marques invisibles d'un copier-coller compris), points, tirets, barres, « (0) »
    phone = re.sub(r"[\s.\-/‐-―​-‏‪-‮⁠-⁩]", "", raw.replace("(0)", ""))
    phone = phone.replace("(", "").replace(")", "")
    if phone.startswith("00"):
        phone = "+" + phone[2:]
    elif re.fullmatch(r"0[1-9]\d{8}", phone):
        phone = f"+{_OVERSEAS.get(phone[:4], '33')}{phone[1:]}"
    # « +33 06… » : le 0 national est de trop
    phone = re.sub(r"^\+(33|262|590|594|596)0(?=[1-9]\d{8}$)", r"+\1", phone)
    if not _E164.match(phone) or not phone.isascii():
        raise ValueError("Numero de telephone invalide")
    return phone
