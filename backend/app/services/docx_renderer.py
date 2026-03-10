from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from docx import Document


def _field_lookup(fields_payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {field["fieldKey"]: field for field in fields_payload["fields"]}


def _string_value(fields: dict[str, dict[str, Any]], key: str) -> str:
    value = fields.get(key, {}).get("value", "")
    return value if isinstance(value, str) else ""


def _bool_value(fields: dict[str, dict[str, Any]], key: str) -> bool:
    value = fields.get(key, {}).get("value", False)
    return value if isinstance(value, bool) else False


def _row_values(fields: dict[str, dict[str, Any]], key: str) -> list[dict[str, str]]:
    value = fields.get(key, {}).get("value", [])
    return value if isinstance(value, list) else []


def _set_paragraph_text(paragraph: Any, text: str) -> None:
    paragraph.text = text


def _find_paragraph_index(paragraphs: list[Any], prefix: str) -> int:
    for index, paragraph in enumerate(paragraphs):
        if paragraph.text.strip().startswith(prefix):
            return index
    raise ValueError(f"Paragraph starting with '{prefix}' not found.")


def _fill_sequential_blank_lines(paragraphs: list[Any], start_index: int, lines: list[str]) -> None:
    cursor = start_index
    for line in lines:
        while cursor < len(paragraphs) and paragraphs[cursor].text.strip():
            cursor += 1
        if cursor >= len(paragraphs):
            break
        _set_paragraph_text(paragraphs[cursor], line)
        cursor += 1


def _format_checkbox(selected: bool) -> str:
    return "X" if selected else " "


def _format_yes_no(selected: bool) -> tuple[str, str]:
    return _format_checkbox(selected), _format_checkbox(not selected)


def _replace_masked_date(value: str) -> str:
    return value or "____/____/____"


def _split_phone(value: str) -> tuple[str, str, str, str]:
    match = re.search(r"\((\d{3})\)\s*(\d{3})-(\d{4})(?:\s*ext\.?\s*(\d+))?", value, re.I)
    if not match:
        return "___", "___", "____", ""
    return match.group(1), match.group(2), match.group(3), match.group(4) or ""


def _split_city_state_zip(value: str) -> tuple[str, str, str]:
    match = re.match(r"\s*(.+?),\s*([A-Za-z]{2,}|[A-Za-z ]+)\s+(\d{5}(?:-\d{4})?)\s*$", value)
    if not match:
        return value, "", ""
    return match.group(1), match.group(2), match.group(3)


def _split_owner_operator(value: str) -> tuple[str, str, str, str]:
    parts = [part.strip() for part in value.split(" / ")]
    while len(parts) < 4:
        parts.append("")
    return parts[0], parts[1], parts[2], parts[3]


def _render_application_type(value: str) -> tuple[str, str, str, str, str, str]:
    mapping = {
        "initial_permit": 0,
        "renewal": 1,
        "significant_mod": 2,
        "minor_permit_mod": 3,
        "group_processing_mpm": 4,
        "administrative_amendment": 5,
    }
    marks = [" "] * 6
    if value in mapping:
        marks[mapping[value]] = "X"
    return tuple(marks)  # type: ignore[return-value]


def _render_requirement_categories(values: list[str]) -> dict[str, str]:
    selected = set(values)
    options = [
        "sip",
        "fip_tip",
        "psd",
        "non_attainment_nsr",
        "minor_source_nsr",
        "section_111",
        "phase_i_acid_rain",
        "phase_ii_acid_rain",
        "stratospheric_ozone",
        "ocs_regulations",
        "neshap",
        "section_112d_mact",
        "section_112g_mact",
        "early_reduction_hap",
        "section_112j_mact",
        "rmp_112r",
        "section_129",
        "naaqs_visibility",
    ]
    return {option: _format_checkbox(option in selected) for option in options}


def render_case_document(template_path: Path, fields_payload: dict[str, Any], output_path: Path) -> Path:
    doc = Document(template_path)
    paragraphs = list(doc.paragraphs)
    fields = _field_lookup(fields_payload)

    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Facility name")],
        f"Facility name {_string_value(fields, 'mailing.facility_name')}",
    )
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Mailing address:")],
        f"Mailing address:  Street or P.O. Box {_string_value(fields, 'mailing.street')}",
    )

    city, state, zip_code = _split_city_state_zip(_string_value(fields, "mailing.city_state_zip"))
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "City ____________________________________ State")],
        f"City {city} State {state}  ZIP {zip_code}",
    )

    contact = _string_value(fields, "mailing.contact")
    if " / " in contact:
        contact_name, contact_title = [part.strip() for part in contact.split(" / ", 1)]
    else:
        contact_name, contact_title = contact, ""
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Contact person:")],
        f"Contact person:  {contact_name} Title {contact_title}",
    )

    area, prefix, line_number, ext = _split_phone(_string_value(fields, "mailing.telephone"))
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Telephone (______")],
        f"Telephone ({area}) {prefix} - {line_number} Ext. {ext}",
    )
    fax_area, fax_prefix, fax_number, _ = _split_phone(_string_value(fields, "mailing.facsimile"))
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Facsimile (")],
        f"Facsimile ({fax_area}) {fax_prefix} - {fax_number}",
    )

    temp_yes, temp_no = _format_yes_no(_bool_value(fields, "location.temporary_source"))
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Temporary source?")],
        f"Temporary source? [{temp_yes}]Yes [{temp_no}]No     Plant site location {_string_value(fields, 'location.plant_site')}",
    )
    _set_paragraph_text(paragraphs[25], "")
    location_city, location_state, location_county_region = _string_value(fields, "location.city_state_county_region"), "", ""
    if " / " in location_city:
        city_state_county_region = [part.strip() for part in location_city.split(" / ")]
        while len(city_state_county_region) < 4:
            city_state_county_region.append("")
        location_city, location_state, county, region = city_state_county_region[:4]
        location_county_region = county
    else:
        region = ""
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "City ____________________________   State")],
        f"City {location_city}   State {location_state}   County {location_county_region}    EPA Region {region}",
    )
    indian_yes, indian_no = _format_yes_no(_bool_value(fields, "location.indian_lands"))
    offshore_yes, offshore_no = _format_yes_no(_bool_value(fields, "location.offshore_source"))
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Indian lands?")],
        f"Indian lands?  [{indian_yes}]YES    [{indian_no}] NO                 An offshore source in federal waters?  [{offshore_yes}]YES    [{offshore_no}] NO",
    )
    non_attainment_value = _string_value(fields, "location.non_attainment")
    non_attainment_yes, non_attainment_no = _format_yes_no(bool(non_attainment_value and non_attainment_value.lower() not in {"no", "false"}))
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Non-attainment area?")],
        f"Non-attainment area?  [{non_attainment_yes}] YES   [{non_attainment_no}]NO            If yes, for what air pollutants? {non_attainment_value}",
    )
    affected_state_value = _string_value(fields, "location.affected_state_radius")
    affected_yes, affected_no = _format_yes_no(bool(affected_state_value and affected_state_value.lower() not in {"no", "false"}))
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Within 50 miles of affected State?")],
        f"Within 50 miles of affected State?  [{affected_yes}] YES   [{affected_no}] NO            If yes, What State(s)? {affected_state_value}",
    )

    owner_name, owner_street, owner_city_state_zip, owner_phone = _split_owner_operator(
        _string_value(fields, "owner.owner_information")
    )
    owner_city, owner_state, owner_zip = _split_city_state_zip(owner_city_state_zip)
    owner_area, owner_prefix, owner_number, owner_ext = _split_phone(owner_phone)
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Name ________________________________  Street/P.O. Box")],
        f"Name {owner_name}  Street/P.O. Box {owner_street}",
    )
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "City _______________________________________  State")],
        f"City {owner_city}  State {owner_state}  ZIP {owner_zip}",
    )
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "Telephone (_____) ______ - __________    Ext")],
        f"Telephone ({owner_area}) {owner_prefix} - {owner_number}    Ext {owner_ext}",
    )

    operator_name, operator_street, operator_city_state_zip, operator_phone = _split_owner_operator(
        _string_value(fields, "operator.operator_information")
    )
    operator_city, operator_state, operator_zip = _split_city_state_zip(operator_city_state_zip)
    operator_area, operator_prefix, operator_number, operator_ext = _split_phone(operator_phone)
    operator_name_idx = _find_paragraph_index(paragraphs, "Name _______________________________  Street/P.O. Box")
    _set_paragraph_text(
        paragraphs[operator_name_idx],
        f"Name {operator_name}  Street/P.O. Box {operator_street}",
    )
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "City _______________________________________ State")],
        f"City {operator_city} State {operator_state}   ZIP {operator_zip}",
    )
    operator_phone_idx = _find_paragraph_index(paragraphs, "Telephone (_____) ______ - __________    Ext")
    if operator_phone_idx != _find_paragraph_index(paragraphs, "Telephone (_____) ______ - __________    Ext"):
        pass
    _set_paragraph_text(
        paragraphs[55],
        f"Telephone ({operator_area}) {operator_prefix} - {operator_number}    Ext {operator_ext}",
    )

    initial, renewal, significant, minor, group_mpm, amendment = _render_application_type(
        _string_value(fields, "application.type")
    )
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "___Initial Permit")],
        f"[{initial}]Initial Permit      [{renewal}] Renewal      [{significant}] Significant Mod      [{minor}] Minor Permit Mod(MPM)",
    )
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "___ Group Processing, MPM")],
        f"[{group_mpm}] Group Processing, MPM             [{amendment}]  Administrative Amendment",
    )
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "For initial permits, when did operations commence?")],
        f"For initial permits, when did operations commence? {_replace_masked_date(_string_value(fields, 'application.operations_commenced'))}",
    )
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "For permit renewal, what is the expiration date of current permit?")],
        f"For permit renewal, what is the expiration date of current permit? {_replace_masked_date(_string_value(fields, 'application.renewal_expiration'))}",
    )

    categories = _render_requirement_categories(_row_values(fields, "requirements.categories"))
    _set_paragraph_text(
        paragraphs[_find_paragraph_index(paragraphs, "___ SIP")],
        f"[{categories['sip']}] SIP                                 [{categories['fip_tip']}] FIP/TIP                            [{categories['psd']}] PSD                       [{categories['non_attainment_nsr']}]Non-attainment NSR",
    )
    _set_paragraph_text(
        paragraphs[75],
        f"[{categories['minor_source_nsr']}] Minor source NSR         [{categories['section_111']}] Section 111                      [{categories['phase_i_acid_rain']}] Phase I acid rain   [{categories['phase_ii_acid_rain']}]Phase II acid rain",
    )
    _set_paragraph_text(
        paragraphs[77],
        f"[{categories['stratospheric_ozone']}] Stratospheric ozone       [{categories['ocs_regulations']}] OCS regulations              [{categories['neshap']}] NESHAP               [{categories['section_112d_mact']}] Sec. 112(d) MACT",
    )
    _set_paragraph_text(
        paragraphs[79],
        f"[{categories['section_112g_mact']}] Sec. 112(g) MACT         [{categories['early_reduction_hap']}] Early reduction of HAP    [{categories['section_112j_mact']}] Sec 112(j) MACT   [{categories['rmp_112r']}] RMP [Sec.112(r)]",
    )
    _set_paragraph_text(
        paragraphs[81],
        f"[{categories['section_129']}] Section 129                    [{categories['naaqs_visibility']}] NAAQS, increments or visibility but for temporary sources (This is rare)",
    )
    deepwater_yes, deepwater_no = _format_yes_no(_bool_value(fields, "requirements.deepwater_port_act"))
    _set_paragraph_text(
        paragraphs[83],
        f"Is the source subject to the Deepwater Port Act?    [{deepwater_yes}]YES  [{deepwater_no}]NO",
    )
    rmp_value = _string_value(fields, "requirements.rmp_registration")
    rmp_yes, rmp_no = _format_yes_no(rmp_value.lower().startswith("yes"))
    rmp_agency = rmp_value.split(" / ", 1)[1] if " / " in rmp_value else ""
    _set_paragraph_text(
        paragraphs[85],
        f"Has a risk management plan been registered? [{rmp_yes}]YES  [{rmp_no}]NO        Agency  {rmp_agency}",
    )
    phase_value = _string_value(fields, "requirements.phase_ii_submission")
    phase_yes, phase_no = _format_yes_no(phase_value.lower().startswith("yes"))
    phase_authority = phase_value.split(" / ", 1)[1] if " / " in phase_value else ""
    _set_paragraph_text(
        paragraphs[87],
        f"Phase II acid rain application submitted? [{phase_yes}]YES  [{phase_no}]NO     If YES, Permitting Authority {phase_authority}",
    )

    restrictions = _string_value(fields, "requirements.generic_restrictions")
    _fill_sequential_blank_lines(paragraphs, 93, [line.strip() for line in restrictions.splitlines() if line.strip()])

    process_rows = _row_values(fields, "process.rows")
    _fill_sequential_blank_lines(
        paragraphs,
        119,
        [f"{row.get('process', '')}\t{row.get('products', '')}\t{row.get('sic', '')}" for row in process_rows],
    )

    emission_unit_rows = _row_values(fields, "emission_units.rows")
    _fill_sequential_blank_lines(
        paragraphs,
        148,
        [f"{row.get('unit_id', '')}\t{row.get('description', '')}" for row in emission_unit_rows],
    )

    emission_summary_rows = _row_values(fields, "emissions.summary")
    summary = emission_summary_rows[0] if emission_summary_rows else {}
    _set_paragraph_text(
        paragraphs[214],
        f"NOx {summary.get('nox', '')}  tons/yr\t    VOC {summary.get('voc', '')}  tons/yr \t  SO2  {summary.get('so2', '')}  tons/yr",
    )
    _set_paragraph_text(
        paragraphs[216],
        f"PM-10 {summary.get('pm10', '')}  tons/yr     CO  {summary.get('co', '')}  tons/yr     Lead  {summary.get('lead', '')}  tons/yr",
    )
    _set_paragraph_text(paragraphs[218], f"Total HAP {summary.get('total_hap', '')}  tons/yr")
    _set_paragraph_text(
        paragraphs[220],
        f"Single HAP with greatest amount {summary.get('single_hap_name', '')}      PTE {summary.get('single_hap_pte', '')}  tons/yr",
    )
    _set_paragraph_text(
        paragraphs[222],
        f"Total of regulated pollutants (for fee calculation), Sec. F, line 5 of form FEE    {summary.get('fee_total', '')}  tons/yr",
    )

    permits = _row_values(fields, "permits.existing")
    permit_lines = [
        f"        Permit number(s) {row.get('permit_number', '')}    Permit type {row.get('permit_type', '')}  Permitting authority {row.get('authority', '')}"
        for row in permits
    ]
    if permit_lines:
        _set_paragraph_text(paragraphs[228], permit_lines[0])
    if len(permit_lines) > 1:
        _set_paragraph_text(paragraphs[230], permit_lines[1])

    _set_paragraph_text(
        paragraphs[235],
        f"Emission unit(s) subject to general permit {_string_value(fields, 'general_permit.units')}",
    )
    gp_status = _string_value(fields, "general_permit.status")
    gp_application = _format_checkbox(gp_status == "application_made")
    gp_coverage = _format_checkbox(gp_status == "coverage_granted")
    _set_paragraph_text(
        paragraphs[237],
        f"Check one:      [{gp_application}] Application made           [{gp_coverage}] Coverage granted",
    )
    _set_paragraph_text(
        paragraphs[239],
        f"General permit identifier  {_string_value(fields, 'general_permit.identifier')}    Expiration Date  {_replace_masked_date(_string_value(fields, 'general_permit.expiration_date'))}",
    )

    cross_yes, cross_no = _format_yes_no(_bool_value(fields, "cross_reference.present"))
    _set_paragraph_text(
        paragraphs[245],
        f"Does this application cross-reference information?      [{cross_yes}] YES      [{cross_no}] NO        (If yes, see instructions)",
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(output_path)
    return output_path
