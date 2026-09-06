"""Synthetic identifier generation for the SUTRA demo corpus.

Every identifier produced here is deliberately drawn from a reserved or
non-allocated range so that no value can collide with a real subscriber,
account, or handset. This is a hard requirement: the corpus is committed to
the repository and must never resemble a real person's data.

Reservation strategy
--------------------
MSISDN   +91 9<SYNTH_BLOCK>xxxxx  — the 90000-90099 block is used exclusively
                                    here and marked in every export header.
IMEI     TAC prefix 99<...>       — GSMA does not allocate TACs beginning 99.
                                    Luhn check digit is still computed so that
                                    downstream validation logic is exercised.
IMSI     MCC 001 (test network)   — ITU-reserved test MCC, never live.
IFSC     SYNB0xxxxxx              — "SYNB" is not an allocated IFSC bank code.
Account  Random 11-14 digits, prefixed per synthetic bank.
Cell ID  MCC 001 / MNC 01         — test network, consistent with IMSI.

Real geography (Chandigarh, Ludhiana, Pune tower coordinates) IS used, because
tower positions are public infrastructure data and the geospatial rules need
plausible distances to be meaningful.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

# --- reserved ranges -------------------------------------------------------

SYNTH_MSISDN_BLOCK = "9000"  # +91 9000x xxxxx
SYNTH_IMEI_TAC = "99"  # unallocated TAC prefix
SYNTH_MCC = "001"  # ITU test MCC
SYNTH_MNC = "01"
SYNTH_IFSC_BANK = "SYNB"

CORPUS_BANNER = (
    "SYNTHETIC TEST DATA - generated for the SUTRA prototype. "
    "Contains no real subscriber, account, or personal information. "
    "MSISDNs use the reserved +91 9000x block; IMSIs use ITU test MCC 001; "
    "IMEIs use unallocated TAC prefix 99; IFSCs use the non-existent bank code SYNB."
)


def _luhn_check_digit(payload: str) -> str:
    """Compute the Luhn check digit for a numeric payload (IMEI uses Luhn)."""
    total = 0
    # Payload is the first 14 IMEI digits; doubling starts at the rightmost.
    for index, char in enumerate(reversed(payload)):
        digit = int(char)
        if index % 2 == 0:  # positions to double, counting from the check digit
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return str((10 - (total % 10)) % 10)


def make_msisdn(rng: random.Random) -> str:
    """Return a synthetic Indian mobile number in E.164 form."""
    return f"+919{SYNTH_MSISDN_BLOCK}{rng.randint(0, 99999):05d}"


def make_imei(rng: random.Random) -> str:
    """Return a synthetic 15-digit IMEI with a valid Luhn check digit."""
    body = SYNTH_IMEI_TAC + f"{rng.randint(0, 10**12 - 1):012d}"
    return body + _luhn_check_digit(body)


def make_imsi(rng: random.Random) -> str:
    """Return a synthetic 15-digit IMSI on the ITU test network."""
    return f"{SYNTH_MCC}{SYNTH_MNC}{rng.randint(0, 10**10 - 1):010d}"


def make_account_number(rng: random.Random) -> str:
    return f"{rng.randint(10**10, 10**11 - 1)}"


def make_ifsc(rng: random.Random) -> str:
    return f"{SYNTH_IFSC_BANK}0{rng.randint(0, 999999):06d}"


def make_vpa(handle: str, bank_hint: str = "synbank") -> str:
    return f"{handle}@{bank_hint}"


def make_utr(rng: random.Random) -> str:
    """Unique Transaction Reference, as it appears on IMPS/NEFT statements."""
    return f"{rng.randint(10**11, 10**12 - 1)}"


# --- geography -------------------------------------------------------------


@dataclass(frozen=True)
class CellSite:
    """A cell tower. Coordinates are real, public infrastructure locations."""

    cell_id: str
    lac: str
    latitude: float
    longitude: float
    label: str
    city: str

    @property
    def cgi(self) -> str:
        """Cell Global Identity, as operators render it in a CDR."""
        return f"{SYNTH_MCC}-{SYNTH_MNC}-{self.lac}-{self.cell_id}"


# Approximate real coordinates for plausible distance computation.
CELL_SITES: dict[str, CellSite] = {
    site.label: site
    for site in [
        # --- Chandigarh (investigating jurisdiction) ---
        CellSite("40101", "1201", 30.7333, 76.7794, "CHD_SEC17", "Chandigarh"),
        CellSite("40102", "1201", 30.7460, 76.7900, "CHD_SEC22", "Chandigarh"),
        CellSite("40103", "1201", 30.7050, 76.8010, "CHD_IND_AREA", "Chandigarh"),
        # --- Ludhiana (mule / broker base) ---
        CellSite("41201", "1310", 30.9010, 75.8573, "LDH_CIVIL_LINES", "Ludhiana"),
        CellSite("41202", "1310", 30.9120, 75.8420, "LDH_GILL_RD", "Ludhiana"),
        CellSite("41203", "1310", 30.8800, 75.8800, "LDH_FOCAL_POINT", "Ludhiana"),
        # --- Pune (victim location) ---
        CellSite("50301", "2104", 18.5204, 73.8567, "PUN_SHIVAJINAGAR", "Pune"),
        CellSite("50302", "2104", 18.5600, 73.7800, "PUN_HINJEWADI", "Pune"),
        # --- Jamtara region (cold-call floor) ---
        CellSite("60401", "3405", 23.9600, 86.8000, "JMT_TOWN", "Jamtara"),
        CellSite("60402", "3405", 23.9300, 86.7600, "JMT_RURAL", "Jamtara"),
        # --- Delhi (transit / cash-out) ---
        CellSite("70501", "1101", 28.6139, 77.2090, "DEL_CP", "Delhi"),
    ]
}


def sites_in(city: str) -> list[CellSite]:
    return [s for s in CELL_SITES.values() if s.city == city]
