"""Select verified fields for an ET/PPU item before drafting pilot guidance."""

from .gps_workflow import PPU_LINK_BLOCKERS


_PARENT_BLOCKERS = PPU_LINK_BLOCKERS | {'missing_measurement', 'conflicting_et_section', 'duplicate_measurement',
                                       'measurement_unit_conflict', 'incomplete_measurement'}


def item_guidance_basis(row, findings, *, topic, activity='', audit):
    item = row['item']
    codes = {finding['code'] for finding in findings}
    if topic == 'scope' and activity and 'incorporated_activity_separate_ppu' in codes:
        incorporation = next(finding for finding in findings if finding['code'] == 'incorporated_activity_separate_ppu')
        parent = incorporation['parent_item']
        parent_row = next(entry for entry in audit['items'] if entry['item'] == parent)
        blockers = [entry for entry in audit['findings'] if entry['item'] == parent
                    and (entry['code'] in _PARENT_BLOCKERS or entry['code'] == parent_row['status'])]
        if blockers:
            return 'review', {}, [*findings, *blockers]
        return 'incorporated', {'I': parent, 'S': activity}, [incorporation]
    if row['status'] != 'matched_quantity' or codes & PPU_LINK_BLOCKERS:
        return 'review', {}, findings
    if topic == 'scope':
        et = row['et']
        count = et['quantity']['text']
        unit = row['ppu']['unit']['text']
        return 'independent', {'I': item, 'Q': f'{count} {unit}'}, [et['quantity'], row['ppu']['unit']]
    if 'measurement_unit_conflict' in codes:
        return 'review', {}, findings
    pending = next((finding for finding in findings if finding['code'] == 'incomplete_measurement'), None)
    if pending and {'evidence', 'acceptance'} & set(pending['pending_fields']):
        return 'acceptance_pending', {'I': item}, [pending]
    measurement = row.get('measurement')
    if measurement and pending is None:
        evidence = measurement['evidence']
        return 'measurable', {'I': item, 'E': evidence['text']}, [evidence]
    return 'review', {}, findings
