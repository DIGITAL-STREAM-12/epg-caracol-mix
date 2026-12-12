from __future__ import annotations

from datetime import datetime, timedelta, timezone
import sys
import xml.etree.ElementTree as ET
import requests

OTT_DISCOVERY_URL = "https://next.mediastream.co/ott?domain=ditu.caracoltv.com"
CHANNEL_SLUG = "caracol-mix"
CHANNEL_ID = "CaracolMix.co"
CHANNEL_NAME_DEFAULT = "Caracol Mix"
OUTPUT_FILE = "epg_caracol_mix_diario.xml"

# Zona horaria de salida en el XMLTV (-0600 = Costa Rica, -0500 = Colombia)
TZ_SALIDA = timezone(timedelta(hours=-6))
DIAS_EPG = 3
HORAS_CONSULTA = DIAS_EPG * 24

HEADERS_HTTP = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://ditu.caracoltv.com",
    "Referer": "https://ditu.caracoltv.com/",
}

GRAPHQL_QUERY = """
query GetChannelEpg($slug: String!, $hours: Int, $page: Int) {
  getLives(filter: { field: "slug", value: $slug }) {
    _id
    name
    slug
    logo
    thumbnail
    schedules(hours: $hours, page: { limit: 0, page: $page }) {
      _id
      name
      description
      date_start
      date_end
      image
      show {
        title
        description
      }
    }
  }
}
"""


def parse_iso_utc(value: str) -> datetime | None:
    if not value:
        return None
    v = value.strip()
    if v.endswith("Z"):
        v = v[:-1] + "+00:00"
    dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ_SALIDA)


def obtener_config_ditu(session: requests.Session) -> tuple[str, dict]:
    resp = session.get(OTT_DISCOVERY_URL, timeout=20)
    resp.raise_for_status()
    app_base_url = (resp.json().get("data") or "").rstrip("/")
    if not app_base_url:
        raise RuntimeError("No se pudo obtener la URL base de configuración de Ditu.")

    rel_resp = session.get(f"{app_base_url}/release.json", timeout=20)
    rel_resp.raise_for_status()
    api_cfg = rel_resp.json()["config"]["api"]

    gql_url = f"{api_cfg['nextUrl'].rstrip('/')}{api_cfg['graphPath']}"
    gql_headers = {
        "Content-Type": "application/json",
        **api_cfg.get("headers", {}),
    }
    return gql_url, gql_headers


def obtener_epg_caracol_mix() -> tuple[dict, list[tuple]]:
    session = requests.Session()
    session.headers.update(HEADERS_HTTP)

    gql_url, gql_headers = obtener_config_ditu(session)

    channel_info = {}
    raw_schedules = []
    seen_keys = set()

    for page in range(1, 6):
        payload = {
            "query": GRAPHQL_QUERY,
            "variables": {
                "slug": CHANNEL_SLUG,
                "hours": HORAS_CONSULTA,
                "page": page,
            },
        }
        r = session.post(gql_url, json=payload, headers=gql_headers, timeout=20)
        r.raise_for_status()
        data = r.json()
        if data.get("errors"):
            raise RuntimeError(f"Error GraphQL: {data['errors']}")

        lives = (data.get("data") or {}).get("getLives") or []
        if not lives:
            break

        if not channel_info:
            channel_info = lives[0]

        page_schedules = lives[0].get("schedules") or []
        if not page_schedules:
            break

        nuevos = 0
        for item in page_schedules:
            key = item.get("_id") or (item.get("date_start"), item.get("name"))
            if key not in seen_keys:
                seen_keys.add(key)
                raw_schedules.append(item)
                nuevos += 1

        if nuevos == 0:
            break

    ahora = datetime.now(TZ_SALIDA)
    limite_fin = ahora + timedelta(days=DIAS_EPG)

    programas = []
    for item in raw_schedules:
        inicio = parse_iso_utc(item.get("date_start", ""))
        fin = parse_iso_utc(item.get("date_end", ""))
        if not inicio or not fin or fin <= inicio:
            continue
        if inicio >= limite_fin:
            continue

        show = item.get("show") or {}
        titulo = (item.get("name") or show.get("title") or "").strip()
        if not titulo:
            continue

        desc = (item.get("description") or show.get("description") or "").strip()
        img = (item.get("image") or "").strip()
        programas.append((inicio, fin, titulo, desc, img))

    programas.sort(key=lambda x: x[0])
    return channel_info, programas


def generar_xmltv(channel_info: dict, programas: list[tuple], output_path: str) -> None:
    root = ET.Element("tv", {"generator-info-name": "Ditu Caracol Mix EPG Scraper"})

    ch = ET.SubElement(root, "channel", {"id": CHANNEL_ID})
    dn = ET.SubElement(ch, "display-name", {"lang": "es"})
    dn.text = (channel_info.get("name") or CHANNEL_NAME_DEFAULT).strip()

    logo = (channel_info.get("logo") or channel_info.get("thumbnail") or "").strip()
    if logo:
        ET.SubElement(ch, "icon", {"src": logo})

    for inicio, fin, titulo, desc, img in programas:
        prog = ET.SubElement(
            root,
            "programme",
            {
                "start": inicio.strftime("%Y%m%d%H%M%S %z"),
                "stop": fin.strftime("%Y%m%d%H%M%S %z"),
                "channel": CHANNEL_ID,
            },
        )
        ET.SubElement(prog, "title", {"lang": "es"}).text = titulo
        if desc:
            ET.SubElement(prog, "desc", {"lang": "es"}).text = desc
        if img:
            ET.SubElement(prog, "icon", {"src": img})

    ET.indent(root, space="  ")
    tree = ET.ElementTree(root)
    tree.write(output_path, encoding="utf-8", xml_declaration=True)


def main() -> int:
    channel_info, programas = obtener_epg_caracol_mix()
    if not programas:
        print("Error: No se encontraron programas para Caracol Mix en Ditu.", file=sys.stderr)
        return 1

    generar_xmltv(channel_info, programas, OUTPUT_FILE)
    print(f"EPG generado correctamente en {OUTPUT_FILE} con {len(programas)} programas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
