"""DLNA / UPnP media server, so smart TVs, game consoles, VLC, Kodi and phone apps
on the home network can find PyMedia and play from it without a browser.

Three parts:
  * SSDP: announces the server on UDP 239.255.255.250:1900 and answers searches
  * Description and ContentDirectory/ConnectionManager services (SOAP over HTTP)
  * /dlna/media, /dlna/stream, /dlna/art, /dlna/sub: files, converted streams,
    artwork and subtitles for the devices

Devices can't sign in, so everything under /dlna only answers requests that come
straight from the local network (not through a reverse proxy or tunnel), and only
while sharing is switched on in Settings.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import os
import platform
import random
import re
import socket
import subprocess
import threading
import time
import uuid as uuidlib
from email.utils import formatdate
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response

from . import __version__, db, media, subtitles
from .config import config, data_dir

log = logging.getLogger("pymedia.dlna")
router = APIRouter()

SSDP_ADDR, SSDP_PORT = "239.255.255.250", 1900
MAX_AGE = 1800
DEVICE_TYPE = "urn:schemas-upnp-org:device:MediaServer:1"
CDS = "urn:schemas-upnp-org:service:ContentDirectory:1"
CMS = "urn:schemas-upnp-org:service:ConnectionManager:1"
SERVER_HEADER = f"Linux/{platform.release()} UPnP/1.0 DLNADOC/1.50 PyMedia/{__version__}"

DLNA_FLAGS_FILE = "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000"
DLNA_FLAGS_STREAM = "DLNA.ORG_OP=00;DLNA.ORG_CI=1;DLNA.ORG_FLAGS=01700000000000000000000000000000"
DLNA_FLAGS_IMAGE = "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=00900000000000000000000000000000"

MIME = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime", ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo", ".wmv": "video/x-ms-wmv", ".webm": "video/webm", ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg", ".ts": "video/vnd.dlna.mpeg-tts", ".m2ts": "video/vnd.dlna.mpeg-tts",
    ".flv": "video/x-flv", ".3gp": "video/3gpp", ".ogv": "video/ogg", ".vob": "video/mpeg", ".divx": "video/x-msvideo",
    ".mp3": "audio/mpeg", ".flac": "audio/flac", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg",
    ".opus": "audio/ogg", ".wav": "audio/wav", ".wma": "audio/x-ms-wma", ".aiff": "audio/aiff", ".aif": "audio/aiff",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp",
    ".bmp": "image/bmp",
}
# formats most TVs play without help; anything else is offered as a converted MPEG-TS stream first
TV_CONTAINERS = {"mp4", "m4v", "mov", "mkv"}
TV_VCODECS = {"h264", "hevc", "mpeg2video"}
TV_ACODECS = {"aac", "ac3", "eac3", "mp3", None}


def device_uuid() -> str:
    u = config.get("dlna_uuid")
    if not u:
        u = str(uuidlib.uuid4())
        config.values["dlna_uuid"] = u
        config.save()
    return u


def friendly_name() -> str:
    return (config.get("dlna_name") or "").strip() or f"PyMedia on {socket.gethostname()}"


def enabled() -> bool:
    return bool(config.get("dlna_enabled", True))


def http_port() -> int:
    return int(os.environ.get("PYMEDIA_RUNNING_PORT") or config["port"])


def update_id() -> int:
    from . import scanner
    return int(scanner.status.get("last_finished") or 1) % 2_000_000_000


# --------------------------------------------------------------------------- access control

FORWARD_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "cf-connecting-ip", "true-client-ip")


def check_access(request: Request) -> None:
    """Only devices on the local network, never through a proxy/tunnel, and only when sharing is on."""
    if not enabled():
        raise HTTPException(404, "DLNA sharing is turned off")
    if any(h in request.headers for h in FORWARD_HEADERS):
        raise HTTPException(403, "Not available through a proxy")
    try:
        ip = ipaddress.ip_address((request.client.host if request.client else "") or "0.0.0.0")
    except ValueError:
        raise HTTPException(403, "Local network only")
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    if not (ip.is_private or ip.is_loopback or ip.is_link_local):
        raise HTTPException(403, "Local network only")


def base_url(request: Request) -> str:
    host = request.headers.get("host") or f"{local_ip_for(request.client.host)}:{http_port()}"
    return f"http://{host}"


# --------------------------------------------------------------------------- network helpers

def local_ip_for(remote: str) -> str:
    """The address of this computer that the given device reaches us on."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((remote, 1))
            return s.getsockname()[0]
    except OSError:
        return primary_ip()


def primary_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; this only picks the route
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def interface_ips() -> list[str]:
    """IPv4 addresses of this computer's network interfaces (not loopback)."""
    ips: list[str] = []

    def add(ip: str) -> None:
        if ip and not ip.startswith(("127.", "169.254.")) and ip not in ips:
            ips.append(ip)
    # Linux: `ip`, macOS/BSD: `ifconfig`; Windows has neither and uses the lookups below
    for cmd, pat in ((["ip", "-4", "-o", "addr", "show", "up"], r"inet (\d+\.\d+\.\d+\.\d+)/"),
                     (["ifconfig"], r"inet (\d+\.\d+\.\d+\.\d+)\s")):
        if os.name == "nt":
            break
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for m in re.finditer(pat, out):
            add(m.group(1))
        if ips:
            break
    if not ips:
        try:
            for fam, *_rest, addr in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                add(addr[0])
        except OSError:
            pass
        add(primary_ip())
    return ips


# --------------------------------------------------------------------------- SSDP

class SSDP:
    """Announces the server and answers M-SEARCH discovery requests."""

    def __init__(self) -> None:
        self.sock: socket.socket | None = None
        self.stop_event = threading.Event()
        self.threads: list[threading.Thread] = []

    def targets(self) -> list[str]:
        return ["upnp:rootdevice", f"uuid:{device_uuid()}", DEVICE_TYPE, CDS, CMS]

    def usn(self, nt: str) -> str:
        u = f"uuid:{device_uuid()}"
        return u if nt == u else f"{u}::{nt}"

    def location(self, ip: str) -> str:
        return f"http://{ip}:{http_port()}/dlna/description.xml"

    def start(self) -> None:
        if self.sock:
            return
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if hasattr(socket, "SO_REUSEPORT"):
                try:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)  # share port 1900 with other UPnP software
                except OSError:
                    pass
            s.bind(("", SSDP_PORT))
            joined = False
            for ip in interface_ips():
                try:
                    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(SSDP_ADDR) + socket.inet_aton(ip))
                    joined = True
                except OSError:
                    pass
            if not joined:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                             socket.inet_aton(SSDP_ADDR) + socket.inet_aton("0.0.0.0"))
            s.settimeout(1.0)
        except OSError as e:
            log.warning("DLNA: can't listen on UDP port %s (%s). TVs won't find PyMedia automatically.", SSDP_PORT, e)
            return
        self.sock = s
        self.stop_event.clear()
        self.threads = [threading.Thread(target=self._listen, daemon=True, name="ssdp-listen"),
                        threading.Thread(target=self._announce_loop, daemon=True, name="ssdp-notify")]
        for t in self.threads:
            t.start()
        log.info("DLNA: sharing as \"%s\" on %s", friendly_name(), ", ".join(interface_ips()) or "no network")

    def stop(self) -> None:
        if not self.sock:
            return
        self._notify("ssdp:byebye")
        self.stop_event.set()
        for t in self.threads:
            t.join(timeout=3)
        try:
            self.sock.close()
        except OSError:
            pass
        self.sock = None

    # -- announcements
    def _notify(self, nts: str) -> None:
        for ip in interface_ips():
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as out:
                    out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
                    out.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
                    for nt in self.targets():
                        lines = ["NOTIFY * HTTP/1.1", f"HOST: {SSDP_ADDR}:{SSDP_PORT}", f"NT: {nt}", f"NTS: {nts}",
                                 f"USN: {self.usn(nt)}"]
                        if nts == "ssdp:alive":
                            lines += [f"CACHE-CONTROL: max-age={MAX_AGE}", f"LOCATION: {self.location(ip)}",
                                      f"SERVER: {SERVER_HEADER}"]
                        out.sendto(("\r\n".join(lines) + "\r\n\r\n").encode(), (SSDP_ADDR, SSDP_PORT))
            except OSError as e:
                log.debug("SSDP notify on %s failed: %s", ip, e)

    def _announce_loop(self) -> None:
        self._notify("ssdp:alive")
        time.sleep(1)
        self._notify("ssdp:alive")  # UDP can get lost; announce twice at start
        while not self.stop_event.wait(MAX_AGE // 3):
            self._notify("ssdp:alive")

    # -- answering searches
    def _listen(self) -> None:
        while not self.stop_event.is_set():
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                self._handle(data.decode("utf-8", "replace"), addr)
            except Exception as e:  # never let one bad packet stop discovery
                log.debug("SSDP: bad packet from %s: %s", addr, e)

    def _handle(self, text: str, addr) -> None:
        if not text.upper().startswith("M-SEARCH"):
            return
        headers = {}
        for line in text.split("\r\n")[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().upper()] = v.strip()
        if headers.get("MAN", "").strip('"') != "ssdp:discover":
            return
        st = headers.get("ST", "")
        if st == "ssdp:all":
            sts = self.targets()
        elif st in self.targets():
            sts = [st]
        else:
            return
        try:
            mx = max(0.0, min(float(headers.get("MX", "1")), 3.0))
        except ValueError:
            mx = 1.0
        ip = local_ip_for(addr[0])

        def reply():
            time.sleep(random.uniform(0, min(mx, 1.0)))  # spread replies, as the spec asks
            for t in sts:
                msg = ("HTTP/1.1 200 OK\r\n" f"CACHE-CONTROL: max-age={MAX_AGE}\r\n" f"DATE: {formatdate(usegmt=True)}\r\n"
                       "EXT:\r\n" f"LOCATION: {self.location(ip)}\r\n" f"SERVER: {SERVER_HEADER}\r\n"
                       f"ST: {t}\r\n" f"USN: {self.usn(t)}\r\n" "Content-Length: 0\r\n\r\n")
                try:
                    self.sock.sendto(msg.encode(), addr)
                except OSError:
                    pass
        threading.Thread(target=reply, daemon=True).start()


ssdp = SSDP()


def start() -> None:
    if enabled():
        device_uuid()
        ssdp.start()


def restart() -> None:
    ssdp.stop()
    start()


# --------------------------------------------------------------------------- description documents

def description_xml() -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<root xmlns="urn:schemas-upnp-org:device-1-0" xmlns:dlna="urn:schemas-dlna-org:device-1-0" xmlns:sec="http://www.sec.co.kr/dlna">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <device>
    <deviceType>{DEVICE_TYPE}</deviceType>
    <friendlyName>{escape(friendly_name())}</friendlyName>
    <manufacturer>PyMedia</manufacturer>
    <manufacturerURL>http://localhost/</manufacturerURL>
    <modelDescription>PyMedia home media server</modelDescription>
    <modelName>PyMedia</modelName>
    <modelNumber>{__version__}</modelNumber>
    <serialNumber>{device_uuid()[:8]}</serialNumber>
    <UDN>uuid:{device_uuid()}</UDN>
    <dlna:X_DLNADOC>DMS-1.50</dlna:X_DLNADOC>
    <sec:ProductCap>smi,DCM10,getMediaInfo.sec,getCaptionInfo.sec</sec:ProductCap>
    <iconList>
      <icon><mimetype>image/png</mimetype><width>120</width><height>120</height><depth>24</depth><url>/dlna/icon-120.png</url></icon>
      <icon><mimetype>image/png</mimetype><width>48</width><height>48</height><depth>24</depth><url>/dlna/icon-48.png</url></icon>
    </iconList>
    <serviceList>
      <service>
        <serviceType>{CDS}</serviceType><serviceId>urn:upnp-org:serviceId:ContentDirectory</serviceId>
        <SCPDURL>/dlna/cds.xml</SCPDURL><controlURL>/dlna/control/cds</controlURL><eventSubURL>/dlna/event/cds</eventSubURL>
      </service>
      <service>
        <serviceType>{CMS}</serviceType><serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId>
        <SCPDURL>/dlna/cms.xml</SCPDURL><controlURL>/dlna/control/cms</controlURL><eventSubURL>/dlna/event/cms</eventSubURL>
      </service>
    </serviceList>
    <presentationURL>/</presentationURL>
  </device>
</root>"""


def _scpd(actions: str, variables: str) -> str:
    return f"""<?xml version="1.0" encoding="utf-8"?>
<scpd xmlns="urn:schemas-upnp-org:service-1-0">
  <specVersion><major>1</major><minor>0</minor></specVersion>
  <actionList>{actions}</actionList>
  <serviceStateTable>{variables}</serviceStateTable>
</scpd>"""


def _action(name: str, ins: list[tuple[str, str]], outs: list[tuple[str, str]]) -> str:
    args = "".join(f"<argument><name>{n}</name><direction>in</direction><relatedStateVariable>{v}</relatedStateVariable></argument>" for n, v in ins)
    args += "".join(f"<argument><name>{n}</name><direction>out</direction><relatedStateVariable>{v}</relatedStateVariable></argument>" for n, v in outs)
    return f"<action><name>{name}</name><argumentList>{args}</argumentList></action>"


def _var(name: str, dtype: str, events: bool = False, allowed: list[str] | None = None) -> str:
    av = ("<allowedValueList>" + "".join(f"<allowedValue>{a}</allowedValue>" for a in allowed) + "</allowedValueList>") if allowed else ""
    return f'<stateVariable sendEvents="{"yes" if events else "no"}"><name>{name}</name><dataType>{dtype}</dataType>{av}</stateVariable>'


CDS_SCPD = _scpd(
    _action("Browse", [("ObjectID", "A_ARG_TYPE_ObjectID"), ("BrowseFlag", "A_ARG_TYPE_BrowseFlag"),
                       ("Filter", "A_ARG_TYPE_Filter"), ("StartingIndex", "A_ARG_TYPE_Index"),
                       ("RequestedCount", "A_ARG_TYPE_Count"), ("SortCriteria", "A_ARG_TYPE_SortCriteria")],
            [("Result", "A_ARG_TYPE_Result"), ("NumberReturned", "A_ARG_TYPE_Count"),
             ("TotalMatches", "A_ARG_TYPE_Count"), ("UpdateID", "A_ARG_TYPE_UpdateID")])
    + _action("Search", [("ContainerID", "A_ARG_TYPE_ObjectID"), ("SearchCriteria", "A_ARG_TYPE_SearchCriteria"),
                         ("Filter", "A_ARG_TYPE_Filter"), ("StartingIndex", "A_ARG_TYPE_Index"),
                         ("RequestedCount", "A_ARG_TYPE_Count"), ("SortCriteria", "A_ARG_TYPE_SortCriteria")],
              [("Result", "A_ARG_TYPE_Result"), ("NumberReturned", "A_ARG_TYPE_Count"),
               ("TotalMatches", "A_ARG_TYPE_Count"), ("UpdateID", "A_ARG_TYPE_UpdateID")])
    + _action("GetSearchCapabilities", [], [("SearchCaps", "SearchCapabilities")])
    + _action("GetSortCapabilities", [], [("SortCaps", "SortCapabilities")])
    + _action("GetSystemUpdateID", [], [("Id", "SystemUpdateID")]),
    _var("A_ARG_TYPE_ObjectID", "string") + _var("A_ARG_TYPE_Result", "string")
    + _var("A_ARG_TYPE_BrowseFlag", "string", allowed=["BrowseMetadata", "BrowseDirectChildren"])
    + _var("A_ARG_TYPE_Filter", "string") + _var("A_ARG_TYPE_SortCriteria", "string")
    + _var("A_ARG_TYPE_SearchCriteria", "string") + _var("A_ARG_TYPE_Index", "ui4")
    + _var("A_ARG_TYPE_Count", "ui4") + _var("A_ARG_TYPE_UpdateID", "ui4")
    + _var("SearchCapabilities", "string") + _var("SortCapabilities", "string")
    + _var("SystemUpdateID", "ui4", events=True) + _var("ContainerUpdateIDs", "string", events=True),
)

CMS_SCPD = _scpd(
    _action("GetProtocolInfo", [], [("Source", "SourceProtocolInfo"), ("Sink", "SinkProtocolInfo")])
    + _action("GetCurrentConnectionIDs", [], [("ConnectionIDs", "CurrentConnectionIDs")])
    + _action("GetCurrentConnectionInfo", [("ConnectionID", "A_ARG_TYPE_ConnectionID")],
              [("RcsID", "A_ARG_TYPE_RcsID"), ("AVTransportID", "A_ARG_TYPE_AVTransportID"),
               ("ProtocolInfo", "A_ARG_TYPE_ProtocolInfo"), ("PeerConnectionManager", "A_ARG_TYPE_ConnectionManager"),
               ("PeerConnectionID", "A_ARG_TYPE_ConnectionID"), ("Direction", "A_ARG_TYPE_Direction"),
               ("Status", "A_ARG_TYPE_ConnectionStatus")]),
    _var("SourceProtocolInfo", "string", events=True) + _var("SinkProtocolInfo", "string", events=True)
    + _var("CurrentConnectionIDs", "string", events=True)
    + _var("A_ARG_TYPE_ConnectionStatus", "string", allowed=["OK", "ContentFormatMismatch", "InsufficientBandwidth", "UnreliableChannel", "Unknown"])
    + _var("A_ARG_TYPE_ConnectionManager", "string")
    + _var("A_ARG_TYPE_Direction", "string", allowed=["Input", "Output"])
    + _var("A_ARG_TYPE_ProtocolInfo", "string") + _var("A_ARG_TYPE_ConnectionID", "i4")
    + _var("A_ARG_TYPE_AVTransportID", "i4") + _var("A_ARG_TYPE_RcsID", "i4"),
)


def source_protocols() -> str:
    mimes = sorted(set(MIME.values()) | {"video/mpeg"})
    return ",".join(f"http-get:*:{m}:*" for m in mimes)


# --------------------------------------------------------------------------- library as DIDL-Lite

def _dur(seconds) -> str | None:
    if not seconds:
        return None
    s = float(seconds)
    return f"{int(s // 3600)}:{int(s % 3600 // 60):02d}:{s % 60:06.3f}"


def _attr(v) -> str:
    return escape(str(v), {'"': "&quot;"})


def tv_friendly(it: dict) -> bool:
    return ((it.get("container") or "") in TV_CONTAINERS and (it.get("vcodec") or "") in TV_VCODECS
            and it.get("acodec") in TV_ACODECS)


def _container(oid: str, parent: str, title: str, count: int, cls: str = "object.container.storageFolder",
               art: str | None = None, extra: str = "") -> str:
    a = f'<upnp:albumArtURI dlna:profileID="JPEG_TN">{escape(art)}</upnp:albumArtURI>' if art else ""
    return (f'<container id="{_attr(oid)}" parentID="{_attr(parent)}" restricted="1" searchable="0" childCount="{count}">'
            f"<dc:title>{escape(title)}</dc:title><upnp:class>{cls}</upnp:class>{a}{extra}</container>")


def _pick_subtitle(item_id: int) -> dict | None:
    subs = db.q("SELECT * FROM subtitles WHERE item_id=? AND text_based=1 ORDER BY forced, id", (item_id,))
    for lang in config["subtitle_languages"]:
        for s in subs:
            if s["lang"] == lang and not s["forced"]:
                return s
    return None


def _item_xml(it: dict, parent: str, base: str) -> str:
    iid = it["id"]
    ext = Path(it["path"]).suffix.lower()
    mime = MIME.get(ext, "application/octet-stream")
    title = it["title"] or Path(it["path"]).stem
    meta = []
    art = f"{base}/dlna/art/item/{iid}.jpg"
    res = []
    size = it.get("size") or ""
    if it["kind"] in ("movie", "episode"):
        cls = "object.item.videoItem.movie" if it["kind"] == "movie" else "object.item.videoItem"
        if it["kind"] == "episode":
            title = f"{it['episode']}. {title}" if it.get("episode") else title
            show = db.q1("SELECT COALESCE(display_name, name) AS n FROM shows WHERE id=?", (it["show_id"],)) if it.get("show_id") else None
            if show:
                meta.append(f"<upnp:seriesTitle>{escape(show['n'])}</upnp:seriesTitle>")
            if it.get("episode") is not None:
                meta.append(f"<upnp:episodeNumber>{it['episode']}</upnp:episodeNumber>")
            if it.get("season") is not None:
                meta.append(f"<upnp:episodeSeason>{it['season']}</upnp:episodeSeason>")
        dur = _dur(it.get("duration"))
        resol = f' resolution="{it["width"]}x{it["height"]}"' if it.get("width") and it.get("height") else ""
        orig = (f'<res protocolInfo="http-get:*:{mime}:{DLNA_FLAGS_FILE}" size="{size}"'
                + (f' duration="{dur}"' if dur else "") + f'{resol}>{escape(f"{base}/dlna/media/{iid}/file{ext}")}</res>')
        conv = (f'<res protocolInfo="http-get:*:video/mpeg:DLNA.ORG_PN=MPEG_TS_HD_NA_ISO;{DLNA_FLAGS_STREAM}"'
                + (f' duration="{dur}"' if dur else "") + f'>{escape(f"{base}/dlna/stream/{iid}.ts")}</res>')
        res = [orig, conv] if tv_friendly(it) else [conv, orig]
        sub = _pick_subtitle(iid)
        if sub:
            surl = f"{base}/dlna/sub/{sub['id']}.srt"
            meta.append(f'<sec:CaptionInfoEx sec:type="srt">{escape(surl)}</sec:CaptionInfoEx>')
            res.append(f'<res protocolInfo="http-get:*:text/srt:*">{escape(surl)}</res>')
        if it.get("overview"):
            meta.append(f"<dc:description>{escape(it['overview'][:400])}</dc:description>"
                        f"<upnp:longDescription>{escape(it['overview'])}</upnp:longDescription>")
        for g in (json.loads(it["genres"]) if it.get("genres") else [])[:3]:
            meta.append(f"<upnp:genre>{escape(g)}</upnp:genre>")
        date = it.get("airdate") or (f"{it['year']}-01-01" if it.get("year") else None)
        if date:
            meta.append(f"<dc:date>{escape(date)}</dc:date>")
    elif it["kind"] == "track":
        cls = "object.item.audioItem.musicTrack"
        alb = db.q1("SELECT title, artist FROM albums WHERE id=?", (it["album_id"],)) if it.get("album_id") else None
        if it.get("artist"):
            meta.append(f"<upnp:artist>{escape(it['artist'])}</upnp:artist><dc:creator>{escape(it['artist'])}</dc:creator>")
        if alb:
            meta.append(f"<upnp:album>{escape(alb['title'])}</upnp:album>")
        if it.get("track_no"):
            meta.append(f"<upnp:originalTrackNumber>{it['track_no']}</upnp:originalTrackNumber>")
        if it.get("year"):
            meta.append(f"<dc:date>{it['year']}-01-01</dc:date>")
        dur = _dur(it.get("duration"))
        res.append(f'<res protocolInfo="http-get:*:{mime}:{DLNA_FLAGS_FILE}" size="{size}"'
                   + (f' duration="{dur}"' if dur else "") + f'>{escape(f"{base}/dlna/media/{iid}/file{ext}")}</res>')
        if ext in (".wma", ".ape", ".wv", ".alac", ".aiff", ".aif"):
            res.insert(0, f'<res protocolInfo="http-get:*:audio/mpeg:DLNA.ORG_PN=MP3;{DLNA_FLAGS_STREAM}"'
                          + (f' duration="{dur}"' if dur else "") + f'>{escape(f"{base}/dlna/stream/{iid}.mp3")}</res>')
    else:
        cls = "object.item.imageItem.photo"
        if it.get("taken_at"):
            meta.append(f"<dc:date>{escape(it['taken_at'][:10])}</dc:date>")
        resol = f' resolution="{it["width"]}x{it["height"]}"' if it.get("width") else ""
        res.append(f'<res protocolInfo="http-get:*:{mime}:{DLNA_FLAGS_IMAGE}" size="{size}"{resol}>'
                   f'{escape(f"{base}/dlna/media/{iid}/file{ext}")}</res>')
        res.append(f'<res protocolInfo="http-get:*:image/jpeg:DLNA.ORG_PN=JPEG_TN;{DLNA_FLAGS_IMAGE}" resolution="160x160">'
                   f"{escape(art)}</res>")
    return (f'<item id="i-{iid}" parentID="{_attr(parent)}" restricted="1"><dc:title>{escape(title)}</dc:title>'
            f'<upnp:class>{cls}</upnp:class><upnp:albumArtURI dlna:profileID="JPEG_TN">{escape(art)}</upnp:albumArtURI>'
            + "".join(meta) + "".join(res) + "</item>")


def _parent_of_item(it: dict) -> str:
    if it["kind"] == "episode":
        return f"sea-{it['show_id']}-{it['season'] or 0}"
    if it["kind"] == "track" and it.get("album_id"):
        return f"alb-{it['album_id']}"
    if it["kind"] == "photo":
        return f"ph-{it['library_id']}-{(it.get('taken_at') or 'unknown')[:7]}"
    return f"lib-{it['library_id']}"


def _lib_children(lib: dict, base: str) -> list[str]:
    lid = lib["id"]
    if lib["kind"] == "shows":
        rows = db.q("""SELECT s.id, COALESCE(s.display_name, s.name) AS t, COUNT(DISTINCT i.season) AS n
                       FROM shows s JOIN items i ON i.show_id=s.id WHERE s.library_id=? GROUP BY s.id ORDER BY t COLLATE NOCASE""", (lid,))
        return [_container(f"show-{r['id']}", f"lib-{lid}", r["t"], r["n"], "object.container.storageFolder",
                           f"{base}/dlna/art/show/{r['id']}.jpg") for r in rows]
    if lib["kind"] == "music":
        rows = db.q("""SELECT a.id, a.title, a.artist, COUNT(i.id) AS n FROM albums a JOIN items i ON i.album_id=a.id
                       WHERE a.library_id=? GROUP BY a.id ORDER BY a.artist COLLATE NOCASE, a.title COLLATE NOCASE""", (lid,))
        return [_container(f"alb-{r['id']}", f"lib-{lid}", r["title"], r["n"], "object.container.album.musicAlbum",
                           f"{base}/dlna/art/album/{r['id']}.jpg", f"<upnp:artist>{escape(r['artist'])}</upnp:artist>") for r in rows]
    if lib["kind"] == "photos":
        rows = db.q("""SELECT COALESCE(substr(taken_at,1,7),'unknown') AS ym, COUNT(*) AS n FROM items
                       WHERE library_id=? GROUP BY ym ORDER BY ym DESC""", (lid,))
        return [_container(f"ph-{lid}-{r['ym']}", f"lib-{lid}", _month(r["ym"]), r["n"]) for r in rows]
    rows = db.q("SELECT * FROM items WHERE library_id=? ORDER BY sort_title COLLATE NOCASE", (lid,))
    return [_item_xml(r, f"lib-{lid}", base) for r in rows]


def _month(ym: str) -> str:
    try:
        return time.strftime("%B %Y", time.strptime(ym, "%Y-%m"))
    except ValueError:
        return "Unknown date"


def browse_children(oid: str, base: str) -> list[str] | None:
    """DIDL fragments for the children of a container, or None if it doesn't exist."""
    if oid == "0":
        libs = db.q("SELECT * FROM libraries ORDER BY name")
        out = []
        for l in libs:
            n = len(_lib_children(l, base)) if l["kind"] != "movies" else db.q1("SELECT COUNT(*) n FROM items WHERE library_id=?", (l["id"],))["n"]
            out.append(_container(f"lib-{l['id']}", "0", l["name"], n))
        return out
    m = re.fullmatch(r"lib-(\d+)", oid)
    if m:
        lib = db.q1("SELECT * FROM libraries WHERE id=?", (int(m.group(1)),))
        return _lib_children(lib, base) if lib else None
    m = re.fullmatch(r"show-(\d+)", oid)
    if m:
        sid = int(m.group(1))
        sh = db.q1("SELECT * FROM shows WHERE id=?", (sid,))
        if not sh:
            return None
        rows = db.q("SELECT season, COUNT(*) AS n FROM items WHERE show_id=? GROUP BY season ORDER BY season", (sid,))
        names = {r["season"]: r["name"] for r in db.q("SELECT season, name FROM seasons WHERE show_id=?", (sid,))}
        return [_container(f"sea-{sid}-{r['season'] or 0}", oid,
                           names.get(r["season"]) or (f"Season {r['season']}" if r["season"] else "Specials"), r["n"],
                           "object.container.storageFolder", f"{base}/dlna/art/season/{sid}-{r['season'] or 0}.jpg") for r in rows]
    m = re.fullmatch(r"sea-(\d+)-(\d+)", oid)
    if m:
        rows = db.q("SELECT * FROM items WHERE show_id=? AND COALESCE(season,0)=? ORDER BY episode, sort_title",
                    (int(m.group(1)), int(m.group(2))))
        return [_item_xml(r, oid, base) for r in rows] if rows else None
    m = re.fullmatch(r"alb-(\d+)", oid)
    if m:
        rows = db.q("SELECT * FROM items WHERE album_id=? ORDER BY COALESCE(disc_no,1), COALESCE(track_no,9999), title", (int(m.group(1)),))
        return [_item_xml(r, oid, base) for r in rows] if rows else None
    m = re.fullmatch(r"ph-(\d+)-(.+)", oid)
    if m:
        lid, ym = int(m.group(1)), m.group(2)
        if ym == "unknown":
            rows = db.q("SELECT * FROM items WHERE library_id=? AND taken_at IS NULL ORDER BY title", (lid,))
        else:
            rows = db.q("SELECT * FROM items WHERE library_id=? AND substr(taken_at,1,7)=? ORDER BY taken_at", (lid, ym))
        return [_item_xml(r, oid, base) for r in rows] if rows else None
    return None


def browse_metadata(oid: str, base: str) -> str | None:
    """DIDL fragment describing one object."""
    if oid == "0":
        return _container("0", "-1", friendly_name(), db.q1("SELECT COUNT(*) n FROM libraries")["n"])
    m = re.fullmatch(r"i-(\d+)", oid)
    if m:
        it = db.q1("SELECT * FROM items WHERE id=?", (int(m.group(1)),))
        return _item_xml(it, _parent_of_item(it), base) if it else None
    kids = browse_children(oid, base)
    if kids is None:
        return None
    title, parent, cls, art = oid, "0", "object.container.storageFolder", None
    if oid.startswith("lib-"):
        l = db.q1("SELECT name FROM libraries WHERE id=?", (int(oid[4:]),))
        title = l["name"] if l else oid
    elif oid.startswith("show-"):
        sh = db.q1("SELECT library_id, COALESCE(display_name,name) AS t FROM shows WHERE id=?", (int(oid[5:]),))
        title, parent, art = sh["t"], f"lib-{sh['library_id']}", f"{base}/dlna/art/show/{oid[5:]}.jpg"
    elif oid.startswith("sea-"):
        _, sid, n = oid.split("-")
        title, parent = (f"Season {n}" if n != "0" else "Specials"), f"show-{sid}"
        art = f"{base}/dlna/art/season/{sid}-{n}.jpg"
    elif oid.startswith("alb-"):
        a = db.q1("SELECT library_id, title FROM albums WHERE id=?", (int(oid[4:]),))
        title, parent, cls = a["title"], f"lib-{a['library_id']}", "object.container.album.musicAlbum"
        art = f"{base}/dlna/art/album/{oid[4:]}.jpg"
    elif oid.startswith("ph-"):
        _, lid, ym = oid.split("-", 2)
        title, parent = _month(ym), f"lib-{lid}"
    return _container(oid, parent, title, len(kids), cls, art)


DIDL_OPEN = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" xmlns:dc="http://purl.org/dc/elements/1.1/" '
             'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" xmlns:dlna="urn:schemas-dlna-org:metadata-1-0/" '
             'xmlns:sec="http://www.sec.co.kr/">')


# --------------------------------------------------------------------------- SOAP

def _soap(service: str, action: str, values: dict) -> Response:
    body = "".join(f"<{k}>{escape(str(v))}</{k}>" for k, v in values.items())
    xml = ('<?xml version="1.0" encoding="utf-8"?>'
           '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
           f'<s:Body><u:{action}Response xmlns:u="{service}">{body}</u:{action}Response></s:Body></s:Envelope>')
    return Response(xml, media_type='text/xml; charset="utf-8"', headers={"EXT": "", "Server": SERVER_HEADER})


def _soap_error(code: int, desc: str) -> Response:
    xml = ('<?xml version="1.0" encoding="utf-8"?>'
           '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" s:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
           '<s:Body><s:Fault><faultcode>s:Client</faultcode><faultstring>UPnPError</faultstring><detail>'
           f'<UPnPError xmlns="urn:schemas-upnp-org:control-1-0"><errorCode>{code}</errorCode><errorDescription>{escape(desc)}</errorDescription></UPnPError>'
           '</detail></s:Fault></s:Body></s:Envelope>')
    return Response(xml, status_code=500, media_type='text/xml; charset="utf-8"')


def _parse_soap(raw: bytes) -> tuple[str, dict]:
    root = ET.fromstring(raw)
    body = next(el for el in root.iter() if el.tag.endswith("}Body") or el.tag == "Body")
    action_el = list(body)[0]
    action = action_el.tag.split("}")[-1]
    args = {child.tag.split("}")[-1]: (child.text or "") for child in action_el}
    return action, args


# --------------------------------------------------------------------------- HTTP endpoints

def _xml(text: str) -> Response:
    return Response(text, media_type='text/xml; charset="utf-8"', headers={"Server": SERVER_HEADER})


@router.get("/dlna/description.xml")
def description(request: Request):
    check_access(request)
    return _xml(description_xml())


@router.get("/dlna/cds.xml")
def cds_scpd(request: Request):
    check_access(request)
    return _xml(CDS_SCPD)


@router.get("/dlna/cms.xml")
def cms_scpd(request: Request):
    check_access(request)
    return _xml(CMS_SCPD)


def _icon(size: int) -> Path:
    out = data_dir() / "cache" / f"dlna-icon-{size}.png"
    if not out.exists():
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (size, size), (27, 31, 42))
        d = ImageDraw.Draw(im)
        s = size / 64
        d.polygon([(24 * s, 17 * s), (49 * s, 32 * s), (24 * s, 47 * s)], fill=(245, 165, 36))
        d.rectangle([13 * s, 17 * s, 18 * s, 47 * s], fill=(160, 112, 34))
        im.save(out)
    return out


@router.get("/dlna/icon-{size}.png")
def icon(size: int, request: Request):
    check_access(request)
    if size not in (48, 120):
        raise HTTPException(404)
    return FileResponse(_icon(size), media_type="image/png")


@router.post("/dlna/control/{svc}")
async def control(svc: str, request: Request):
    check_access(request)
    try:
        action, args = _parse_soap(await request.body())
    except (ET.ParseError, StopIteration, IndexError):
        return _soap_error(401, "Invalid Action")
    if svc == "cds":
        base = base_url(request)
        if action in ("Browse", "Search"):
            if action == "Search":  # searching isn't offered; answer politely with nothing
                return _soap(CDS, action, {"Result": DIDL_OPEN + "</DIDL-Lite>", "NumberReturned": 0,
                                           "TotalMatches": 0, "UpdateID": update_id()})
            oid = args.get("ObjectID", "0") or "0"
            flag = args.get("BrowseFlag", "BrowseDirectChildren")
            try:
                start = int(args.get("StartingIndex") or 0)
                count = int(args.get("RequestedCount") or 0)
            except ValueError:
                return _soap_error(402, "Invalid Args")
            if flag == "BrowseMetadata":
                one = await asyncio.to_thread(browse_metadata, oid, base)
                if one is None:
                    return _soap_error(701, "No such object")
                parts, total = [one], 1
            else:
                kids = await asyncio.to_thread(browse_children, oid, base)
                if kids is None:
                    return _soap_error(701, "No such object")
                total = len(kids)
                parts = kids[start:start + count] if count else kids[start:]
            return _soap(CDS, action, {"Result": DIDL_OPEN + "".join(parts) + "</DIDL-Lite>",
                                       "NumberReturned": len(parts), "TotalMatches": total, "UpdateID": update_id()})
        if action == "GetSearchCapabilities":
            return _soap(CDS, action, {"SearchCaps": ""})
        if action == "GetSortCapabilities":
            return _soap(CDS, action, {"SortCaps": ""})
        if action == "GetSystemUpdateID":
            return _soap(CDS, action, {"Id": update_id()})
        if action == "X_GetFeatureList":  # asked by Samsung TVs
            feat = ('<?xml version="1.0" encoding="UTF-8"?><Features xmlns="urn:schemas-upnp-org:av:avs">'
                    '<Feature name="samsung.com_BASICVIEW" version="1"><container id="0" type="object.item.videoItem"/>'
                    '<container id="0" type="object.item.audioItem"/><container id="0" type="object.item.imageItem"/></Feature></Features>')
            return _soap(CDS, action, {"FeatureList": feat})
        return _soap_error(401, "Invalid Action")
    if svc == "cms":
        if action == "GetProtocolInfo":
            return _soap(CMS, action, {"Source": source_protocols(), "Sink": ""})
        if action == "GetCurrentConnectionIDs":
            return _soap(CMS, action, {"ConnectionIDs": "0"})
        if action == "GetCurrentConnectionInfo":
            return _soap(CMS, action, {"RcsID": -1, "AVTransportID": -1, "ProtocolInfo": "", "PeerConnectionManager": "",
                                       "PeerConnectionID": -1, "Direction": "Output", "Status": "OK"})
        return _soap_error(401, "Invalid Action")
    raise HTTPException(404)


@router.api_route("/dlna/event/{svc}", methods=["SUBSCRIBE", "UNSUBSCRIBE"])
async def events(svc: str, request: Request):
    """Event subscriptions: accepted, with the one initial event some players wait for."""
    check_access(request)
    if request.method == "UNSUBSCRIBE":
        return Response(status_code=200)
    sid = request.headers.get("sid") or f"uuid:{uuidlib.uuid4()}"
    callback = re.findall(r"<([^>]+)>", request.headers.get("callback", ""))
    if callback and svc in ("cds", "cms"):
        if svc == "cds":
            props = {"SystemUpdateID": update_id(), "ContainerUpdateIDs": ""}
        else:
            props = {"SourceProtocolInfo": source_protocols(), "SinkProtocolInfo": "", "CurrentConnectionIDs": "0"}
        body = ('<?xml version="1.0" encoding="utf-8"?><e:propertyset xmlns:e="urn:schemas-upnp-org:event-1-0">'
                + "".join(f"<e:property><{k}>{escape(str(v))}</{k}></e:property>" for k, v in props.items())
                + "</e:propertyset>")

        def send():
            time.sleep(0.5)  # after our reply has arrived
            try:
                httpx.request("NOTIFY", callback[0], content=body, timeout=5, trust_env=False,
                              headers={"Content-Type": 'text/xml; charset="utf-8"', "NT": "upnp:event",
                                       "NTS": "upnp:propchange", "SID": sid, "SEQ": "0"})
            except httpx.HTTPError:
                pass
        threading.Thread(target=send, daemon=True).start()
    return Response(status_code=200, headers={"SID": sid, "TIMEOUT": "Second-1800", "Server": SERVER_HEADER})


def _dlna_headers(response: Response, flags: str, mime: str | None = None) -> Response:
    response.headers["transferMode.dlna.org"] = "Interactive" if mime and mime.startswith("image/") else "Streaming"
    response.headers["contentFeatures.dlna.org"] = flags
    response.headers["Server"] = SERVER_HEADER
    return response


def _item(item_id: int) -> dict:
    it = db.q1("SELECT * FROM items WHERE id=?", (item_id,))
    if not it:
        raise HTTPException(404)
    return it


@router.api_route("/dlna/media/{item_id}/{name}", methods=["GET", "HEAD"])
def dlna_media(item_id: int, name: str, request: Request):
    """The original file, with seeking (HTTP ranges)."""
    check_access(request)
    it = _item(item_id)
    ext = Path(it["path"]).suffix.lower()
    mime = MIME.get(ext, "application/octet-stream")
    flags = (DLNA_FLAGS_IMAGE if mime.startswith("image/") else DLNA_FLAGS_FILE)
    if request.method == "HEAD":
        try:
            size = os.path.getsize(it["path"])
        except OSError:
            raise HTTPException(404)
        r = Response(status_code=200, media_type=mime, headers={"Content-Length": str(size), "Accept-Ranges": "bytes"})
    else:
        from .server import _send_file
        r = _send_file(it["path"], request, mime)
    _dlna_headers(r, flags, mime)
    if request.headers.get("getcaptioninfo.sec") == "1" and it["kind"] in ("movie", "episode"):
        sub = _pick_subtitle(item_id)
        if sub:
            r.headers["CaptionInfo.sec"] = f"{base_url(request)}/dlna/sub/{sub['id']}.srt"
    return r


@router.api_route("/dlna/stream/{item_id}.{fmt}", methods=["GET", "HEAD"])
async def dlna_stream(item_id: int, fmt: str, request: Request):
    """Converted on the fly for devices that can't play the original: MPEG-TS video / MP3 audio."""
    check_access(request)
    it = _item(item_id)
    if fmt == "ts" and it["kind"] in ("movie", "episode"):
        mime, cmd = "video/mpeg", tv_transcode_cmd(it)
    elif fmt == "mp3" and it["kind"] == "track":
        mime, cmd = "audio/mpeg", media.audio_transcode_cmd(it, 0)
    else:
        raise HTTPException(404)
    flags = ("DLNA.ORG_PN=MPEG_TS_HD_NA_ISO;" if fmt == "ts" else "DLNA.ORG_PN=MP3;") + DLNA_FLAGS_STREAM
    if request.method == "HEAD":
        return _dlna_headers(Response(status_code=200, media_type=mime), flags, mime)
    from .server import _pipe
    return _dlna_headers(await _pipe(cmd, request, mime), flags, mime)


def tv_transcode_cmd(it: dict) -> list[str]:
    """MPEG-TS with H.264 + AAC: the format almost every TV plays."""
    copy_video = it.get("vcodec") == "h264"
    cmd = [media.ffmpeg_bin(), "-hide_banner", "-v", "error", "-nostdin", "-i", it["path"],
           "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn"]
    if copy_video:
        cmd += ["-c:v", "copy", "-bsf:v", "h264_mp4toannexb"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
                "-g", "50"]
    return cmd + ["-c:a", "aac", "-ac", "2", "-b:a", "192k", "-f", "mpegts", "-muxdelay", "0", "pipe:1"]


def _art_source(kind: str, key: str) -> str | None:
    if kind == "item":
        it = db.q1("SELECT * FROM items WHERE id=?", (int(key),))
        if not it:
            return None
        if it["kind"] == "photo":
            return it["path"]
        if it["kind"] == "track" and it["album_id"]:
            a = db.q1("SELECT cover FROM albums WHERE id=?", (it["album_id"],))
            return a["cover"] if a else None
        if it.get("poster") and os.path.exists(it["poster"]):
            return it["poster"]
        if it["kind"] in ("movie", "episode"):
            t = media.video_thumbnail(it["path"], it["duration"])
            return str(t) if t else None
        return None
    if kind == "show":
        s = db.q1("SELECT poster FROM shows WHERE id=?", (int(key),))
        return s["poster"] if s else None
    if kind == "season":
        sid, n = key.split("-")
        r = db.q1("SELECT poster FROM seasons WHERE show_id=? AND season=?", (int(sid), int(n)))
        if r and r["poster"]:
            return r["poster"]
        return _art_source("show", sid)
    if kind == "album":
        a = db.q1("SELECT cover FROM albums WHERE id=?", (int(key),))
        return a["cover"] if a else None
    return None


@router.api_route("/dlna/art/{kind}/{key}.jpg", methods=["GET", "HEAD"])
def dlna_art(kind: str, key: str, request: Request):
    """Small JPEG artwork (DLNA thumbnails must be JPEG, at most 160x160 for JPEG_TN)."""
    check_access(request)
    try:
        src = _art_source(kind, key)
    except (ValueError, TypeError):
        src = None
    if not src or not os.path.exists(src):
        src = str(_icon(120))
    thumb = media.image_thumbnail(src, 160) or src
    r = FileResponse(thumb, media_type="image/jpeg")
    return _dlna_headers(r, "DLNA.ORG_PN=JPEG_TN;" + DLNA_FLAGS_IMAGE, "image/jpeg")


@router.get("/dlna/sub/{sid}.srt")
def dlna_sub(sid: int, request: Request):
    """Subtitles as SRT, the format TVs understand."""
    check_access(request)
    s = db.q1("SELECT * FROM subtitles WHERE id=?", (sid,))
    if not s or not s["text_based"]:
        raise HTTPException(404)
    if s["path"] and s["path"].lower().endswith(".srt"):
        data, _ = subtitles.subtitle_raw(s)
    else:
        vtt = subtitles.subtitle_vtt(s) or ""
        r = subprocess.run([media.ffmpeg_bin(), "-v", "error", "-f", "webvtt", "-i", "pipe:0", "-f", "srt", "pipe:1"],
                           input=vtt.encode(), capture_output=True, timeout=60, **media.NO_WINDOW)
        data = r.stdout
    return Response(data, media_type="text/srt; charset=utf-8", headers={"Server": SERVER_HEADER})
