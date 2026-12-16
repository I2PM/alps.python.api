"""IRIs split into namespace and local name as Jena's Util.splitNamespaceXML does (FORMAT.md in alps.conformance).

The local name is the longest XML NCName at the end of the IRI that starts with a letter or '_' (not with a digit,
'-' or '.', and never containing '%'); a %-escape is never split. Characters are UTF-16 code units, as in Java,
and the tables are Xerces' XMLChar (XML 1.0, Appendix B) as Jena ships it, dumped from Jena itself.
"""

from __future__ import annotations

from bisect import bisect_right


def _table(spec: str) -> tuple[list[int], list[int]]:
    starts, ends = [], []
    for item in spec.split():
        first, _, last = item.partition("-")
        starts.append(int(first, 16))
        ends.append(int(last or first, 16))
    return starts, ends


_NAME_START = _table(
    "0041-005A 005F 0061-007A 00C0-00D6 00D8-00F6 00F8-0131 0134-013E 0141-0148 014A-017E 0180-01C3 01CD-01F0 "
    "01F4-01F5 01FA-0217 0250-02A8 02BB-02C1 0386 0388-038A 038C 038E-03A1 03A3-03CE 03D0-03D6 03DA 03DC 03DE "
    "03E0 03E2-03F3 0401-040C 040E-044F 0451-045C 045E-0481 0490-04C4 04C7-04C8 04CB-04CC 04D0-04EB 04EE-04F5 "
    "04F8-04F9 0531-0556 0559 0561-0586 05D0-05EA 05F0-05F2 0621-063A 0641-064A 0671-06B7 06BA-06BE 06C0-06CE "
    "06D0-06D3 06D5 06E5-06E6 0905-0939 093D 0958-0961 0985-098C 098F-0990 0993-09A8 09AA-09B0 09B2 09B6-09B9 "
    "09DC-09DD 09DF-09E1 09F0-09F1 0A05-0A0A 0A0F-0A10 0A13-0A28 0A2A-0A30 0A32-0A33 0A35-0A36 0A38-0A39 "
    "0A59-0A5C 0A5E 0A72-0A74 0A85-0A8B 0A8D 0A8F-0A91 0A93-0AA8 0AAA-0AB0 0AB2-0AB3 0AB5-0AB9 0ABD 0AE0 "
    "0B05-0B0C 0B0F-0B10 0B13-0B28 0B2A-0B30 0B32-0B33 0B36-0B39 0B3D 0B5C-0B5D 0B5F-0B61 0B85-0B8A 0B8E-0B90 "
    "0B92-0B95 0B99-0B9A 0B9C 0B9E-0B9F 0BA3-0BA4 0BA8-0BAA 0BAE-0BB5 0BB7-0BB9 0C05-0C0C 0C0E-0C10 0C12-0C28 "
    "0C2A-0C33 0C35-0C39 0C60-0C61 0C85-0C8C 0C8E-0C90 0C92-0CA8 0CAA-0CB3 0CB5-0CB9 0CDE 0CE0-0CE1 0D05-0D0C "
    "0D0E-0D10 0D12-0D28 0D2A-0D39 0D60-0D61 0E01-0E2E 0E30 0E32-0E33 0E40-0E45 0E81-0E82 0E84 0E87-0E88 0E8A "
    "0E8D 0E94-0E97 0E99-0E9F 0EA1-0EA3 0EA5 0EA7 0EAA-0EAB 0EAD-0EAE 0EB0 0EB2-0EB3 0EBD 0EC0-0EC4 0F40-0F47 "
    "0F49-0F69 10A0-10C5 10D0-10F6 1100 1102-1103 1105-1107 1109 110B-110C 110E-1112 113C 113E 1140 114C 114E "
    "1150 1154-1155 1159 115F-1161 1163 1165 1167 1169 116D-116E 1172-1173 1175 119E 11A8 11AB 11AE-11AF "
    "11B7-11B8 11BA 11BC-11C2 11EB 11F0 11F9 1E00-1E9B 1EA0-1EF9 1F00-1F15 1F18-1F1D 1F20-1F45 1F48-1F4D "
    "1F50-1F57 1F59 1F5B 1F5D 1F5F-1F7D 1F80-1FB4 1FB6-1FBC 1FBE 1FC2-1FC4 1FC6-1FCC 1FD0-1FD3 1FD6-1FDB "
    "1FE0-1FEC 1FF2-1FF4 1FF6-1FFC 2126 212A-212B 212E 2180-2182 3007 3021-3029 3041-3094 30A1-30FA 3105-312C "
    "4E00-9FA5 AC00-D7A3 ")

_NAME = _table(
    "002D-002E 0030-0039 0041-005A 005F 0061-007A 00B7 00C0-00D6 00D8-00F6 00F8-0131 0134-013E 0141-0148 "
    "014A-017E 0180-01C3 01CD-01F0 01F4-01F5 01FA-0217 0250-02A8 02BB-02C1 02D0-02D1 0300-0345 0360-0361 "
    "0386-038A 038C 038E-03A1 03A3-03CE 03D0-03D6 03DA 03DC 03DE 03E0 03E2-03F3 0401-040C 040E-044F 0451-045C "
    "045E-0481 0483-0486 0490-04C4 04C7-04C8 04CB-04CC 04D0-04EB 04EE-04F5 04F8-04F9 0531-0556 0559 0561-0586 "
    "0591-05A1 05A3-05B9 05BB-05BD 05BF 05C1-05C2 05C4 05D0-05EA 05F0-05F2 0621-063A 0640-0652 0660-0669 "
    "0670-06B7 06BA-06BE 06C0-06CE 06D0-06D3 06D5-06E8 06EA-06ED 06F0-06F9 0901-0903 0905-0939 093C-094D "
    "0951-0954 0958-0963 0966-096F 0981-0983 0985-098C 098F-0990 0993-09A8 09AA-09B0 09B2 09B6-09B9 09BC "
    "09BE-09C4 09C7-09C8 09CB-09CD 09D7 09DC-09DD 09DF-09E3 09E6-09F1 0A02 0A05-0A0A 0A0F-0A10 0A13-0A28 "
    "0A2A-0A30 0A32-0A33 0A35-0A36 0A38-0A39 0A3C 0A3E-0A42 0A47-0A48 0A4B-0A4D 0A59-0A5C 0A5E 0A66-0A74 "
    "0A81-0A83 0A85-0A8B 0A8D 0A8F-0A91 0A93-0AA8 0AAA-0AB0 0AB2-0AB3 0AB5-0AB9 0ABC-0AC5 0AC7-0AC9 0ACB-0ACD "
    "0AE0 0AE6-0AEF 0B01-0B03 0B05-0B0C 0B0F-0B10 0B13-0B28 0B2A-0B30 0B32-0B33 0B36-0B39 0B3C-0B43 0B47-0B48 "
    "0B4B-0B4D 0B56-0B57 0B5C-0B5D 0B5F-0B61 0B66-0B6F 0B82-0B83 0B85-0B8A 0B8E-0B90 0B92-0B95 0B99-0B9A 0B9C "
    "0B9E-0B9F 0BA3-0BA4 0BA8-0BAA 0BAE-0BB5 0BB7-0BB9 0BBE-0BC2 0BC6-0BC8 0BCA-0BCD 0BD7 0BE7-0BEF 0C01-0C03 "
    "0C05-0C0C 0C0E-0C10 0C12-0C28 0C2A-0C33 0C35-0C39 0C3E-0C44 0C46-0C48 0C4A-0C4D 0C55-0C56 0C60-0C61 "
    "0C66-0C6F 0C82-0C83 0C85-0C8C 0C8E-0C90 0C92-0CA8 0CAA-0CB3 0CB5-0CB9 0CBE-0CC4 0CC6-0CC8 0CCA-0CCD "
    "0CD5-0CD6 0CDE 0CE0-0CE1 0CE6-0CEF 0D02-0D03 0D05-0D0C 0D0E-0D10 0D12-0D28 0D2A-0D39 0D3E-0D43 0D46-0D48 "
    "0D4A-0D4D 0D57 0D60-0D61 0D66-0D6F 0E01-0E2E 0E30-0E3A 0E40-0E4E 0E50-0E59 0E81-0E82 0E84 0E87-0E88 0E8A "
    "0E8D 0E94-0E97 0E99-0E9F 0EA1-0EA3 0EA5 0EA7 0EAA-0EAB 0EAD-0EAE 0EB0-0EB9 0EBB-0EBD 0EC0-0EC4 0EC6 "
    "0EC8-0ECD 0ED0-0ED9 0F18-0F19 0F20-0F29 0F35 0F37 0F39 0F3E-0F47 0F49-0F69 0F71-0F84 0F86-0F8B 0F90-0F95 "
    "0F97 0F99-0FAD 0FB1-0FB7 0FB9 10A0-10C5 10D0-10F6 1100 1102-1103 1105-1107 1109 110B-110C 110E-1112 113C "
    "113E 1140 114C 114E 1150 1154-1155 1159 115F-1161 1163 1165 1167 1169 116D-116E 1172-1173 1175 119E 11A8 "
    "11AB 11AE-11AF 11B7-11B8 11BA 11BC-11C2 11EB 11F0 11F9 1E00-1E9B 1EA0-1EF9 1F00-1F15 1F18-1F1D 1F20-1F45 "
    "1F48-1F4D 1F50-1F57 1F59 1F5B 1F5D 1F5F-1F7D 1F80-1FB4 1FB6-1FBC 1FBE 1FC2-1FC4 1FC6-1FCC 1FD0-1FD3 "
    "1FD6-1FDB 1FE0-1FEC 1FF2-1FF4 1FF6-1FFC 20D0-20DC 20E1 2126 212A-212B 212E 2180-2182 3005 3007 3021-302F "
    "3031-3035 3041-3094 3099-309A 309D-309E 30A1-30FA 30FC-30FE 3105-312C 4E00-9FA5 AC00-D7A3 ")


def _within(table: tuple[list[int], list[int]], unit: int) -> bool:
    at = bisect_right(table[0], unit) - 1
    return at >= 0 and unit <= table[1][at]


def _units(iri: str) -> list[int]:
    data = iri.encode("utf-16-le", "surrogatepass")
    return [data[k] | data[k + 1] << 8 for k in range(0, len(data), 2)]


def _split_index(units: list[int], iri: str) -> int:
    """Where the local name starts, in UTF-16 code units (Util.splitNamespaceXML)."""
    lg = len(units)
    if lg == 0:
        return 0
    i = lg - 1
    while i >= 1 and _within(_NAME, units[i]):
        i -= 1
    j = i + 1
    if j >= lg:
        return lg
    # never split a %-escape
    if j >= 2 and units[j - 2] == 0x25:
        j += 1
    if j >= 1 and units[j - 1] == 0x25:
        j += 2
        if j > lg:
            return lg
    while j < lg:
        if _within(_NAME_START, units[j]):
            if j == 7 and iri.startswith("mailto:"):
                j += 1
                continue
            break
        j += 1
    return j


def split(iri: str) -> tuple[str, str]:
    """(namespace, local name) of an IRI, as Jena's Resource.getNameSpace() and getLocalName() give them."""
    units = _units(iri)
    j = _split_index(units, iri)
    if j == len(units):
        return iri, ""
    data = iri.encode("utf-16-le", "surrogatepass")
    return (data[:2 * j].decode("utf-16-le", "surrogatepass"), data[2 * j:].decode("utf-16-le", "surrogatepass"))


def namespace(iri: str) -> str:
    return split(iri)[0]


def local_name(iri: str) -> str:
    return split(iri)[1]


def last_segment(iri: str) -> str:
    """The part after the last '#' or '/', or the whole text if there is none or nothing follows it (the Java
    library's GraphDocument.localName: element names in messages, generated IDs, SHACL rule names)."""
    cut = max(iri.rfind("#"), iri.rfind("/"))
    return iri[cut + 1:] if 0 <= cut < len(iri) - 1 else iri
