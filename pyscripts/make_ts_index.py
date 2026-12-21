import glob
import os

from acdh_cfts_pyutils import CFTS_COLLECTION
from acdh_cfts_pyutils import TYPESENSE_CLIENT as client
from acdh_tei_pyutils.utils import (
    check_for_hash,
    extract_fulltext_with_spacing,
    get_xmlid,
    make_entity_label,
    normalize_string,
    TeiReader
)
from tqdm import tqdm
from typesense.exceptions import ObjectNotFound

files = glob.glob("./data/editions/*.xml")
tag_blacklist = [
    "abbr",
    "del",
]

XML_ID = "{http://www.w3.org/XML/1998/namespace}id"  # how lxml spells xml:id

LT_1934 = os.environ.get("LT_1934")
if LT_1934:
    COLLECTION_NAME = "tillich-briefe-1"
else:
    COLLECTION_NAME = "tillich-briefe"
MIN_DATE = "1887"


try:
    client.collections[COLLECTION_NAME].delete()
except ObjectNotFound:
    pass

current_schema = {
    "name": COLLECTION_NAME,
    "enable_nested_fields": True,
    "metadata": {
        "owners": ["Peter Andorfer", "Thomas Klampfl"],
        "description": "https://github.com/TillichCorrespondence/tillich-briefe-static",
        "service_ids": [22113],
    },
    "fields": [
        {"name": "id", "type": "string", "sort": True},
        {"name": "rec_id", "type": "string", "sort": True},
        {"name": "title", "type": "string", "sort": True},
        {"name": "full_text", "type": "string", "sort": True},
        {
            "name": "year",
            "type": "int32",
            "optional": True,
            "facet": True,
            "sort": True,
        },
        {"name": "sender", "type": "object[]", "facet": True, "optional": True},
        {"name": "receiver", "type": "object[]", "facet": True, "optional": True},
        {"name": "persons", "type": "object[]", "facet": True, "optional": True},
        {"name": "places", "type": "object[]", "facet": True, "optional": True},
        {"name": "works", "type": "object[]", "facet": True, "optional": True},
        {"name": "bibles", "type": "string[]", "facet": True, "optional": True},
    ],
}
# function use listperson.xml to check for the unique right spelling of persons, 
# since in the letters their names often vary (Hannah Tillich, Hannah Werner etc.)
def load_person_lookup(path="data/indices/listperson.xml"):
    """Return {"tillich_person_id__1": "Abaelard, Peter", ...}"""
    lookup = {}
    list_doc = TeiReader(path)
    for person in list_doc.any_xpath(".//tei:person[@xml:id]"):
        person_id = person.get(XML_ID)
        names = person.xpath("./tei:persName", namespaces={"tei": "http://www.tei-c.org/ns/1.0"})
        if person_id and names:
            # take the first persName; normalize like the other labels
            lookup[person_id] = normalize_string("".join(names[0].itertext()))
    return lookup


PERSON_LOOKUP = load_person_lookup()

# function to get all persName from correspAction and use their name from listperson.xml
def extract_persons(doc, action_type, x, fallback_label="Kein Absender"):
    persons = []
    for pers in doc.any_xpath(f'.//tei:correspAction[@type="{action_type}"]/tei:persName'):
        ref = pers.get("ref")
        person_id = check_for_hash(ref) if ref else None
        name_in_doc = normalize_string("".join(pers.itertext()))

        # the ref is the source of truth: prefer the name from listperson
        label = PERSON_LOOKUP.get(person_id)
        if label is None:
            if person_id:
                print(f"{person_id} (in {x}) not found in listperson.xml, using name from document")
            label = name_in_doc

        persons.append({"label": label, "id": person_id})

    if not persons:
        print(f"{action_type} issues in {x}: no persName found")
        persons.append({"label": fallback_label, "id": None})
    return persons

client.collections.create(current_schema)
dates = set()
records = []
cfts_records = []
for x in tqdm(files, total=len(files)):
    cfts_record = {
        "project": COLLECTION_NAME,
    }
    record = {}

    doc = TeiReader(x)
    try:
        body = doc.any_xpath(".//tei:body")[0]
    except IndexError:
        continue
    record["id"] = os.path.split(x)[-1].replace(".xml", "")
    cfts_record["id"] = record["id"]
    cfts_record["resolver"] = (
        f"https://tillich-briefe.acdh.oeaw.ac.at/{record['id']}.html"
    )
    record["rec_id"] = os.path.split(x)[-1].replace(".xml", "")
    cfts_record["rec_id"] = record["rec_id"]
    record["title"] = extract_fulltext_with_spacing(
        doc.any_xpath(".//tei:titleStmt/tei:title[1]")[0]
    )
    cfts_record["title"] = record["title"]
    try:
        date_str = doc.any_xpath("//tei:date[@type='sort']/@when")[0]
    except IndexError:
        date_str = MIN_DATE
    try:
        record["year"] = int(date_str[:4])
        cfts_record["year"] = int(date_str[:4])
    except ValueError:
        pass
    record["sender"] = extract_persons(doc, "sent", x)
   
    record["receiver"] = extract_persons(doc, "received", x, fallback_label="Kein Empfänger")

    record["persons"] = []
    cfts_record["persons"] = []
    for y in doc.any_xpath(".//tei:back//tei:person"):
        item = {"id": get_xmlid(y), "label": make_entity_label(y.xpath("./*[1]")[0])[0]}
        record["persons"].append(item)
        cfts_record["persons"].append(item["label"])

    record["works"] = []
    cfts_record["works"] = []
    for y in doc.any_xpath(".//tei:back//tei:biblStruct"):
        item = {
            "id": get_xmlid(y),
            "label": y.attrib["n"],
        }
        record["works"].append(item)
        cfts_record["works"].append(item["label"])

    record["places"] = []
    cfts_record["places"] = []
    for y in doc.any_xpath(".//tei:back//tei:place"):
        item = {"id": get_xmlid(y), "label": make_entity_label(y.xpath("./*[1]")[0])[0]}
        record["places"].append(item)
        cfts_record["places"].append(item["label"])

    record["bibles"] = []
    for y in doc.any_xpath(".//tei:rs[@type='bible' and @ref]/@ref"):
        record["bibles"].append(y)

    record["full_text"] = extract_fulltext_with_spacing(
        body, tag_blacklist=tag_blacklist
    )
    cfts_record["full_text"] = record["full_text"]
    records.append(record)
    cfts_records.append(cfts_record)

make_index = client.collections[COLLECTION_NAME].documents.import_(records)
print(make_index)
print(f"done with indexing {COLLECTION_NAME}")

make_index = CFTS_COLLECTION.documents.import_(cfts_records, {"action": "upsert"})
print(make_index)
print(f"done with cfts-index {COLLECTION_NAME}")
