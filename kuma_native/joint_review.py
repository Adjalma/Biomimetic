"""Review decisions for pre-segmented PPU evidence in the joint GRU experiment."""
import re

_ITEM = re.compile(r"(?:^|;)\s*(?:item|identificador)\s*:\s*(\d+)\s*(?=;|$)", re.I)
_QUANTITY = re.compile(r"(?:^|;)\s*(?:quantidade|quantitativo)\s*:\s*([^;]+)", re.I)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


def ppu_review(rows):
    """Check explicit quantities against predictions. Return a review reason or None."""
    seen = {}
    candidates = []
    for source, prediction in rows:
        identifiers = _ITEM.findall(source)
        quantities = [value.strip() for value in _QUANTITY.findall(source)]
        if len(identifiers) != 1:
            return 'item_ambiguous'
        if len(quantities) > 1:
            return 'quantity_conflict'
        if not quantities or not _NUMBER.fullmatch(quantities[0]):
            return 'quantity_missing_or_invalid'
        item = int(identifiers[0])
        quantity = quantities[0]
        if item in seen:
            return 'quantity_conflict' if seen[item] != quantity else 'duplicate_item'
        seen[item] = quantity
        candidates.append((item, quantity, prediction))
    for item, quantity, prediction in candidates:
        if len(prediction) < 4 or prediction[0] != str(item) or prediction[3] != quantity:
            return 'prediction_mismatch'
    return None if seen else 'no_items'


_LOCATION = re.compile(
    r"(?:^|;)\s*(?:local(?: de execução)?|unidade de execução)\s*:\s*([^;]+)",
    re.I,
)


def location_review(source, predicted):
    """Check explicit ET location labels in a pre-segmented header."""
    locations = {value.strip() for value in _LOCATION.findall(source) if value.strip()}
    if not locations:
        return 'location_missing'
    if len(locations) > 1:
        return 'location_conflict'
    if predicted not in locations:
        return 'location_prediction_mismatch'
    return None
