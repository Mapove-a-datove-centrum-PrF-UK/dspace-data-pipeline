"""
Builds an INSPIRE metadata record (ISO 19139, INSPIRE TG Metadata 2.0) from the metadata form output
(GeoCCMM deposit JSON, key "record") and the GIS metadata extracted by geometadata_extractor.py.

The structure follows a record made in Micka that passed the INSPIRE validator.
Extracted GIS metadata (bbox, crs_uri, representation, resolution_slot) win over the record.
A missing mandatory element is written with gco:nilReason="missing" and reported in the warnings.
"""
from __future__ import annotations

import json
import re
import uuid
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

# Metadata point of contact
METADATA_ORGANISATION = "Mapové a datové centrum PřF UK"
METADATA_EMAIL = "mdc@natur.cuni.cz"

# Unique resource identifier and resource locator until DSpace assigns a handle (pass identifier= then)
IDENTIFIER_PLACEHOLDER = "https://www.natur.cuni.cz/"

NS = {
    "gmd": "http://www.isotc211.org/2005/gmd",
    "gco": "http://www.isotc211.org/2005/gco",
    "gmx": "http://www.isotc211.org/2005/gmx",
    "gml": "http://www.opengis.net/gml/3.2",
    "xlink": "http://www.w3.org/1999/xlink",
    "xsi": "http://www.w3.org/2001/XMLSchema-instance",
}
SCHEMA_LOCATION = (
    "http://www.isotc211.org/2005/gmd "
    "https://inspire.ec.europa.eu/draft-schemas/inspire-md-schemas-temp/apiso-inspire/apiso-inspire.xsd"
)
ISO_CODELISTS = "http://standards.iso.org/iso/19139/resources/gmxCodelists.xml#"
LANGUAGE_CODELIST = "http://www.loc.gov/standards/iso639-2/"
LIMITATIONS_CODELIST = "http://inspire.ec.europa.eu/metadata-codelist/LimitationsOnPublicAccess/"
# Protocol of each link, required by the validator (WWW:DOWNLOAD, WWW:LINK, OGC:WMS ...)
PROTOCOL_CODELIST = "https://services.cuzk.gov.cz/registry/codelist/OnlineResourceProtocolValue/"

# INSPIRE themes: code -> (Czech label, English label)
THEMES = {
    "rs": ("Souřadnicové referenční systémy", "Coordinate reference systems"),
    "gg": ("Systémy zeměpisných souřadnicových sítí", "Geographical grid systems"),
    "gn": ("Zeměpisné názvy", "Geographical names"),
    "au": ("Územní správní jednotky", "Administrative units"),
    "ad": ("Adresy", "Addresses"),
    "cp": ("Katastrální parcely", "Cadastral parcels"),
    "tn": ("Dopravní sítě", "Transport networks"),
    "hy": ("Vodopis", "Hydrography"),
    "ps": ("Chráněná území", "Protected sites"),
    "el": ("Nadmořská výška", "Elevation"),
    "lc": ("Krajinný pokryv", "Land cover"),
    "oi": ("Ortofotosnímky", "Orthoimagery"),
    "ge": ("Geologie", "Geology"),
    "su": ("Statistické jednotky", "Statistical units"),
    "bu": ("Budovy", "Buildings"),
    "so": ("Půda", "Soil"),
    "lu": ("Využití území", "Land use"),
    "hh": ("Lidské zdraví a bezpečnost", "Human health and safety"),
    "us": ("Veřejné služby a služby veřejné správy", "Utility and governmental services"),
    "ef": ("Zařízení pro monitorování životního prostředí", "Environmental monitoring facilities"),
    "pf": ("Výrobní a průmyslová zařízení", "Production and industrial facilities"),
    "af": ("Zemědělská a akvakulturní zařízení", "Agricultural and aquaculture facilities"),
    "pd": ("Rozložení obyvatelstva – demografie", "Population distribution — demography"),
    "am": ("Správní oblasti / chráněná pásma / regulovaná území a jednotky podávající hlášení",
           "Area management/restriction/regulation zones and reporting units"),
    "nz": ("Oblasti ohrožené přírodními riziky", "Natural risk zones"),
    "ac": ("Atmosférické podmínky", "Atmospheric conditions"),
    "mf": ("Meteorologicko-zeměpisné prvky", "Meteorological geographical features"),
    "of": ("Oceánograficko-zeměpisné prvky", "Oceanographic geographical features"),
    "sr": ("Mořské oblasti", "Sea regions"),
    "br": ("Biogeografické oblasti", "Bio-geographical regions"),
    "hb": ("Stanoviště a biotopy", "Habitats and biotopes"),
    "sd": ("Rozložení druhů", "Species distribution"),
    "er": ("Energetické zdroje", "Energy resources"),
    "mr": ("Nerostné suroviny", "Mineral resources"),
}
THEME_THESAURUS = ("GEMET - INSPIRE themes, version 1.0", "http://www.eionet.europa.eu/gemet/inspire_themes", "2008-06-01")

REGULATION_HREF = "http://data.europa.eu/eli/reg/2010/1089"
REGULATION_TITLE = {
    "cs": "Nařízení Komise (EU) č. 1089/2010 ze dne 23. listopadu 2010, kterým se provádí směrnice "
          "Evropského parlamentu a Rady 2007/2/ES, pokud jde o interoperabilitu sad prostorových dat "
          "a služeb prostorových dat",
    "en": "Commission Regulation (EU) No 1089/2010 of 23 November 2010 implementing Directive 2007/2/EC "
          "of the European Parliament and of the Council as regards interoperability of spatial data sets and services",
}
NOT_EVALUATED = {"cs": "Shoda s nařízením nebyla hodnocena.", "en": "Conformity with the regulation was not evaluated."}
NO_LIMITATIONS = {"cs": "Bez omezení veřejného přístupu", "en": "No limitations to public access"}

# file-type authority codes (publications.europa.eu) -> format name
FORMAT_LABELS = {"GPKG": "GeoPackage", "SHP": "ESRI Shapefile", "GEOJSON": "GeoJSON", "CSV": "CSV",
                 "TIFF": "TIFF", "GEOTIFF": "GeoTIFF", "GML": "GML", "KML": "KML", "ZIP": "ZIP", "JSON": "JSON"}

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EPSG_RE = re.compile(r"/EPSG/\d+/(\d+)$")

for _prefix, _uri in NS.items():
    ET.register_namespace(_prefix, _uri)


# --------------------------------------------------------------------------- XML helpers

def _q(name: str) -> str:
    """'gmd:title' -> '{namespace}title'"""
    prefix, local = name.split(":")
    return f"{{{NS[prefix]}}}{local}"


def _sub(parent, tag, text=None, attrs=None):
    el = ET.SubElement(parent, _q(tag), {(_q(k) if ":" in k else k): v for k, v in (attrs or {}).items()})
    if text is not None:
        el.text = text
    return el


def _char(parent, tag, text):
    _sub(_sub(parent, tag), "gco:CharacterString", text)


def _text(parent, tag, text, href=None):
    """gmx:Anchor when there is a link, gco:CharacterString otherwise."""
    if href:
        _sub(_sub(parent, tag), "gmx:Anchor", text, {"xlink:href": href})
    else:
        _char(parent, tag, text)


def _nil(parent, tag, reason="missing"):
    _sub(parent, tag, attrs={"gco:nilReason": reason})


def _code(parent, tag, element, value, codelist=None):
    _sub(_sub(parent, tag), f"gmd:{element}", value,
         {"codeList": codelist or ISO_CODELISTS + element, "codeListValue": value})


def _date(parent, tag, value, date_type):
    ci_date = _sub(_sub(parent, tag), "gmd:CI_Date")
    _sub(_sub(ci_date, "gmd:date"), "gco:Date", value)
    _code(ci_date, "gmd:dateType", "CI_DateTypeCode", date_type)


def _party(parent, tag, role, organisation, email, individual=None):
    party = _sub(_sub(parent, tag), "gmd:CI_ResponsibleParty")
    if individual:
        _char(party, "gmd:individualName", individual)
    _char(party, "gmd:organisationName", organisation)
    address = _sub(_sub(_sub(_sub(party, "gmd:contactInfo"), "gmd:CI_Contact"), "gmd:address"), "gmd:CI_Address")
    _char(address, "gmd:electronicMailAddress", email)
    _code(party, "gmd:role", "CI_RoleCode", role)


def _keywords(parent, terms, thesaurus=None):
    """terms: [(text, href)], thesaurus: (title, href, date)"""
    kw = _sub(_sub(parent, "gmd:descriptiveKeywords"), "gmd:MD_Keywords")
    for text, href in terms:
        _text(kw, "gmd:keyword", text, href)
    if thesaurus:
        title, href, pub_date = thesaurus
        citation = _sub(_sub(kw, "gmd:thesaurusName"), "gmd:CI_Citation")
        _text(citation, "gmd:title", title, href)
        if DATE_RE.match(pub_date or ""):
            _date(citation, "gmd:date", pub_date, "publication")
        else:
            _nil(citation, "gmd:date")


# --------------------------------------------------------------------------- record helpers

def _values(record: dict, key: str) -> list[str]:
    return [v.strip() for v in record.get(key, []) if isinstance(v, str) and v.strip()]


def _first(record: dict, key: str) -> str:
    values = _values(record, key)
    return values[0] if values else ""


def _parts(value: str, count: int) -> list[str]:
    """Splits a semicolon-separated GeoCCMM slot into `count` parts."""
    parts = [p.strip() for p in value.split(";")]
    return (parts + [""] * count)[:count]


def _last_segment(uri: str) -> str:
    return uri.rstrip("/").rsplit("/", 1)[-1]


def _link(value: str) -> str | None:
    return value if value.startswith("http") else None


# --------------------------------------------------------------------------- main function

def create_inspire_xml(deposit_path: str | Path, gis_metadata: dict, output_path: str | Path,
                       identifier: str | None = None) -> dict:
    """
    Writes an INSPIRE ISO 19139 record.

    :param deposit_path: metadata form output (deposit JSON with the GeoCCMM fields under "record")
    :param gis_metadata: output of geometadata_extractor.extract_gis_metadata()
    :param output_path: where to write the XML
    :param identifier: unique resource identifier (DSpace handle URL); IDENTIFIER_PLACEHOLDER if not given
    :return: {"path", "file_identifier", "warnings"}
    """
    with open(deposit_path, "r", encoding="utf-8") as f:
        deposit = json.load(f)
    record = deposit["record"]
    warnings: list[str] = []

    md_language = _first(record, "geoccmm.metadata.language")
    lang = "cs" if md_language in ("cze", "ces") else "en"
    title = _first(record, "dc.title")

    if not identifier:
        identifier = IDENTIFIER_PLACEHOLDER
        warnings.append(f"Resource identifier is the placeholder {IDENTIFIER_PLACEHOLDER}; pass identifier=.")

    root = ET.Element(_q("gmd:MD_Metadata"), {_q("xsi:schemaLocation"): SCHEMA_LOCATION})

    # Metadata record ---------------------------------------------------------
    file_identifier = str(uuid.uuid5(uuid.NAMESPACE_URL, f"geoccmm-deposit:{deposit['id']}"))
    _char(root, "gmd:fileIdentifier", file_identifier)
    _code(root, "gmd:language", "LanguageCode", md_language, LANGUAGE_CODELIST)
    _code(root, "gmd:characterSet", "MD_CharacterSetCode", "utf8")
    _code(root, "gmd:hierarchyLevel", "MD_ScopeCode", "dataset")
    _party(root, "gmd:contact", "pointOfContact", METADATA_ORGANISATION, METADATA_EMAIL)
    _sub(_sub(root, "gmd:dateStamp"), "gco:Date", date.today().isoformat())
    _char(root, "gmd:metadataStandardName", "ISO 19115/INSPIRE_TG2")
    _char(root, "gmd:metadataStandardVersion", "2003/cor.1/2006")

    crs = gis_metadata.get("crs_uri") or _first(record, "geoccmm.crs")
    if crs:
        match = EPSG_RE.search(crs)
        rs_id = _sub(_sub(_sub(_sub(root, "gmd:referenceSystemInfo"), "gmd:MD_ReferenceSystem"),
                          "gmd:referenceSystemIdentifier"), "gmd:RS_Identifier")
        _text(rs_id, "gmd:code", f"EPSG:{match.group(1)}" if match else crs, _link(crs))
    else:
        warnings.append("CRS is missing (mandatory).")
        _nil(root, "gmd:referenceSystemInfo")

    # Identification --------------------------------------------------------------
    ident = _sub(_sub(root, "gmd:identificationInfo"), "gmd:MD_DataIdentification")
    citation = _sub(_sub(ident, "gmd:citation"), "gmd:CI_Citation")
    _char(citation, "gmd:title", title)
    for key, date_type in (("dc.date.created", "creation"), ("dc.date.issued", "publication"),
                           ("geoccmm.revised", "revision")):
        value = _first(record, key)
        if DATE_RE.match(value):
            _date(citation, "gmd:date", value, date_type)
    version = _first(record, "geoccmm.version")
    if version:
        _char(citation, "gmd:edition", version)
    md_id = _sub(_sub(citation, "gmd:identifier"), "gmd:MD_Identifier")
    _text(md_id, "gmd:code", identifier, _link(identifier))

    _char(ident, "gmd:abstract", "\n\n".join(_values(record, "dc.description.abstract")))

    contact = deposit.get("contact") or {}
    if contact.get("email"):
        _party(ident, "gmd:pointOfContact", "pointOfContact", METADATA_ORGANISATION,
               contact["email"], contact.get("name"))
    else:
        warnings.append("deposit['contact'] has no e-mail; the data contact uses METADATA_EMAIL.")
        _party(ident, "gmd:pointOfContact", "pointOfContact", METADATA_ORGANISATION, METADATA_EMAIL)

    # Keywords: INSPIRE theme, vocabularies (GEMET ...), free keywords
    themes = []
    for theme_uri in _values(record, "geoccmm.theme"):
        labels = THEMES.get(_last_segment(theme_uri))
        if labels:
            themes.append((labels[0] if lang == "cs" else labels[1], theme_uri))
        else:
            warnings.append(f"Unknown INSPIRE theme '{theme_uri}'.")
    if themes:
        _keywords(ident, themes, THEME_THESAURUS)
    else:
        warnings.append("INSPIRE theme is missing (mandatory).")

    vocabularies: dict[tuple, list] = {}
    for row in _values(record, "geoccmm.keyword"):
        term, term_iri, vocabulary, vocabulary_iri, vocabulary_date = _parts(row, 5)
        vocabularies.setdefault((vocabulary, vocabulary_iri, vocabulary_date), []).append((term, _link(term_iri)))
    for (vocabulary, vocabulary_iri, vocabulary_date), terms in vocabularies.items():
        _keywords(ident, terms, (vocabulary, _link(vocabulary_iri), vocabulary_date) if vocabulary else None)

    free = [(term, None) for term in _values(record, "dc.subject")]
    if free:
        _keywords(ident, free)

    # Conditions for access and use: licence + extra conditions
    use = _sub(_sub(ident, "gmd:resourceConstraints"), "gmd:MD_LegalConstraints")
    _code(use, "gmd:useConstraints", "MD_RestrictionCode", "otherRestrictions")
    licence = _first(record, "dc.rights.uri") or deposit.get("licence", "")
    _text(use, "gmd:otherConstraints", _first(record, "dc.rights") or licence, _link(licence))
    for condition in _values(record, "geoccmm.conditions"):
        _char(use, "gmd:otherConstraints", condition)

    # Limitations on public access (empty = no limitations)
    access = _sub(_sub(ident, "gmd:resourceConstraints"), "gmd:MD_LegalConstraints")
    _code(access, "gmd:accessConstraints", "MD_RestrictionCode", "otherRestrictions")
    for row in _values(record, "geoccmm.limitation") or ["noLimitations;"]:
        limitation, explanation = _parts(row, 2)
        code = _last_segment(limitation)
        _text(access, "gmd:otherConstraints", NO_LIMITATIONS[lang] if code == "noLimitations" else code,
              _link(limitation) or LIMITATIONS_CODELIST + code)
        if explanation:
            _char(access, "gmd:otherConstraints", explanation)

    # Spatial representation and resolution
    representation = gis_metadata.get("representation") or _first(record, "geoccmm.representation")
    if representation:
        _code(ident, "gmd:spatialRepresentationType", "MD_SpatialRepresentationTypeCode", representation)
    else:
        warnings.append("Spatial representation is missing (mandatory).")
        _nil(ident, "gmd:spatialRepresentationType")

    resolutions = [gis_metadata["resolution_slot"]] if gis_metadata.get("resolution_slot") else _values(
        record, "geoccmm.resolution")
    for row in resolutions:
        distance, scale = _parts(row, 2)
        resolution = _sub(_sub(ident, "gmd:spatialResolution"), "gmd:MD_Resolution")
        if distance:
            _sub(_sub(resolution, "gmd:distance"), "gco:Distance", distance, {"uom": "m"})
        else:
            fraction = _sub(_sub(resolution, "gmd:equivalentScale"), "gmd:MD_RepresentativeFraction")
            _sub(_sub(fraction, "gmd:denominator"), "gco:Integer", scale)

    # Resource language and topic category
    for code in _values(record, "dc.language.iso"):
        _code(ident, "gmd:language", "LanguageCode", code, LANGUAGE_CODELIST)
    for topic in _values(record, "geoccmm.topic"):
        _sub(_sub(ident, "gmd:topicCategory"), "gmd:MD_TopicCategoryCode", topic)

    # Extent: bounding box, places, period
    extent = _sub(_sub(ident, "gmd:extent"), "gmd:EX_Extent")
    bboxes = [gis_metadata["bbox"]] if gis_metadata.get("bbox") else _values(record, "geoccmm.bbox")
    if not bboxes:
        warnings.append("Bounding box is missing (mandatory).")
        _nil(extent, "gmd:geographicElement")
    for row in bboxes:
        box = _sub(_sub(extent, "gmd:geographicElement"), "gmd:EX_GeographicBoundingBox")
        for tag, value in zip(("westBoundLongitude", "eastBoundLongitude", "southBoundLatitude",
                               "northBoundLatitude"), _parts(row, 4)):
            _sub(_sub(box, f"gmd:{tag}"), "gco:Decimal", value)
    for place in _values(record, "geoccmm.place"):
        description = _sub(_sub(extent, "gmd:geographicElement"), "gmd:EX_GeographicDescription")
        place_id = _sub(_sub(description, "gmd:geographicIdentifier"), "gmd:MD_Identifier")
        _text(place_id, "gmd:code", _last_segment(place), _link(place))
    for i, row in enumerate(_values(record, "geoccmm.period"), start=1):
        start, end = _parts(row, 2)
        temporal = _sub(_sub(extent, "gmd:temporalElement"), "gmd:EX_TemporalExtent")
        period = _sub(_sub(temporal, "gmd:extent"), "gml:TimePeriod", attrs={"gml:id": f"period{i}"})
        _sub(period, "gml:beginPosition", start)
        _sub(period, "gml:endPosition", end, None if end else {"indeterminatePosition": "now"})

    # Distribution: formats and links ------------------------------------------------
    distribution = _sub(_sub(root, "gmd:distributionInfo"), "gmd:MD_Distribution")
    rows = [_parts(row, 5) for row in _values(record, "geoccmm.distribution")]  # name; format; version; bytes; url
    for file_format, format_version in dict.fromkeys((r[1], r[2]) for r in rows if r[1]):
        md_format = _sub(_sub(distribution, "gmd:distributionFormat"), "gmd:MD_Format")
        code = _last_segment(file_format)
        _text(md_format, "gmd:name", FORMAT_LABELS.get(code.upper(), code), _link(file_format))
        if format_version:
            _char(md_format, "gmd:version", format_version)
        else:
            _nil(md_format, "gmd:version", "unknown")

    links = [(url, "WWW:DOWNLOAD", name, "download") for name, _, _, _, url in rows if url]  # url, protocol, name, function
    for row in _values(record, "geoccmm.service"):
        url, name, protocol = _parts(row, 3)
        links.append((url, protocol or "WWW:LINK", name, None))
    if not links:
        links.append((identifier, "WWW:LINK", title, "information"))
    options = _sub(_sub(distribution, "gmd:transferOptions"), "gmd:MD_DigitalTransferOptions")
    for url, protocol, name, function in links:
        online = _sub(_sub(options, "gmd:onLine"), "gmd:CI_OnlineResource")
        _sub(_sub(online, "gmd:linkage"), "gmd:URL", url)
        _text(online, "gmd:protocol", _last_segment(protocol), _link(protocol) or PROTOCOL_CODELIST + protocol)
        if name:
            _char(online, "gmd:name", name)
        if function:
            _code(online, "gmd:function", "CI_OnLineFunctionCode", function)

    # Data quality: conformity and lineage --------------------------------------------
    quality = _sub(_sub(root, "gmd:dataQualityInfo"), "gmd:DQ_DataQuality")
    _code(_sub(_sub(quality, "gmd:scope"), "gmd:DQ_Scope"), "gmd:level", "MD_ScopeCode", "dataset")
    for row in _values(record, "geoccmm.conformity") or ["notEvaluated;"]:
        degree, explanation = _parts(row, 2)
        degree = _last_segment(degree)
        result = _sub(_sub(_sub(_sub(quality, "gmd:report"), "gmd:DQ_DomainConsistency"), "gmd:result"),
                      "gmd:DQ_ConformanceResult")
        spec = _sub(_sub(result, "gmd:specification"), "gmd:CI_Citation")
        _text(spec, "gmd:title", REGULATION_TITLE[lang], REGULATION_HREF)
        _date(spec, "gmd:date", "2010-12-08", "publication")
        _char(result, "gmd:explanation", explanation or NOT_EVALUATED[lang])
        if degree in ("conformant", "notConformant"):
            _sub(_sub(result, "gmd:pass"), "gco:Boolean", "true" if degree == "conformant" else "false")
        else:
            _nil(result, "gmd:pass", "unknown")
    lineage = _sub(_sub(quality, "gmd:lineage"), "gmd:LI_Lineage")
    _char(lineage, "gmd:statement", "\n\n".join(_values(record, "geoccmm.lineage")))

    # Write ---------------------------------------------------------------------------
    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    tree.write(output_path, encoding="UTF-8", xml_declaration=True)
    return {"path": str(output_path), "file_identifier": file_identifier, "warnings": warnings}
