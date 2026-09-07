"""Existing conservative tag classifier; no acoustic/dialect verification."""
import json
import re
import subprocess
import tempfile
import os

SPA_LANGS = {
    "spa", "es", "esp", "spa-419", "es-419", "es-mx", "es-la", "es-419-x",
    "mex", "sp", "spl", "spa-mx", "spa-la", "spa-419-x", "es-es-419",
}

AMBIGUOUS_LANGS = {"", "und", "mis", "unk", "unknown", "qaa", "mul", "none", "lat"}

NO_DIALOGUE_LANGS = {"zxx"}

RE_SPA_TITLE = re.compile(
    r"(latino|latin[ao]m|espa[nñ]ol|spanish|castellano|castilian|mexic|latam|"
    r"es-?419|\bLAT\b|\bESP\b)", re.I)

RE_NOT_LATINO_TITLE = re.compile(
    r"(castellano|castilian|espa[nñ]a\b|\bspain\b|iberic|portugu|brasil|brazil|"
    r"\benglish\b|ingl[eé]s|\bfrench\b|franc[eé]s|italian|italiano|\bdub\s*ita)", re.I)

def audio_streams(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=index:stream_tags=language,title",
         "-of", "json", path],
        capture_output=True, text=True, timeout=180)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "ffprobe fallo").strip().splitlines()[-1][:200])
    return json.loads(r.stdout or "{}").get("streams", []) or []

def classify_tracks(streams):
    """Clasifica a partir de una lista de pistas ya leidas.

    Separado de ffprobe a proposito: permite re-puntuar el inventario completo
    de 16.7k archivos en frio, sin re-escanear el pool (20 min de I/O en ZFS).
    -> (status, detalle). status in OK|SIN_ESPANOL|SOSPECHOSO|REVISAR_TAG|NO_APLICA.
    """
    if not streams:
        return "SIN_ESPANOL", "sin pistas de audio"

    spa, ambiguous, others, tag_lies, nodial = [], [], [], [], []
    for s in streams:
        tags = s.get("tags") or {}
        lang = (tags.get("language") or "").strip().lower()
        title = (tags.get("title") or "").strip()
        desc = f"a:{s.get('index')} lang={lang or '-'}" + (f" title={title!r}" if title else "")
        if lang in SPA_LANGS:
            spa.append(desc)
            if title and RE_NOT_LATINO_TITLE.search(title):
                tag_lies.append(desc)
        elif lang in NO_DIALOGUE_LANGS:
            nodial.append(desc)
        elif lang in AMBIGUOUS_LANGS:
            ambiguous.append(desc + (" <- title dice espanol" if title and RE_SPA_TITLE.search(title) else ""))
        else:
            others.append(desc)
            # tag no-espanol pero title dice espanol: el caso de T1 en la otra direccion
            if title and RE_SPA_TITLE.search(title):
                ambiguous.append(desc + " <- title dice espanol, tag NO")

    if spa:
        if tag_lies and len(spa) == len(tag_lies):
            return "REVISAR_TAG", "; ".join(tag_lies)
        return "OK", "espanol etiquetado; dialecto no verificado; " + "; ".join(spa)
    if ambiguous:
        return "SOSPECHOSO", "; ".join(ambiguous)
    # solo pistas sin dialogo: no existe doblaje que pedir
    if nodial and not others:
        return "NO_APLICA", "; ".join(nodial)
    return "SIN_ESPANOL", "; ".join(others) or "sin pistas utiles"

def classify(path):
    try:
        streams = audio_streams(path)
    except Exception as e:
        return "ERROR", f"ffprobe: {e}"
    return classify_tracks(streams)

def make_sample(dirpath, name, tracks):
    """Genera un video corto con las pistas de audio pedidas: [(lang, title)].

    MKV a proposito: el muxer mp4 NO conserva 'es-MX' (lo normaliza) ni los
    title por pista, asi que un fixture .mp4 falla por el CONTENEDOR, no por el
    clasificador -- eso hace ruido y esconde los bugs de verdad.
    """
    path = os.path.join(dirpath, name)
    cmd = ["ffmpeg", "-y", "-v", "error",
           "-f", "lavfi", "-i", "color=c=black:s=160x120:d=1"]
    for _ in tracks:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono:d=1"]
    cmd += ["-map", "0:v", "-c:v", "libx264", "-t", "1", "-pix_fmt", "yuv420p"]
    for i, _ in enumerate(tracks):
        cmd += ["-map", f"{i + 1}:a"]
    cmd += ["-c:a", "aac", "-shortest"]
    for i, (lang, title) in enumerate(tracks):
        if lang:
            cmd += [f"-metadata:s:a:{i}", f"language={lang}"]
        if title:
            cmd += [f"-metadata:s:a:{i}", f"title={title}"]
    cmd += [path]
    subprocess.run(cmd, check=True, capture_output=True, timeout=180)
    return path

def self_test():
    """Demuestra el gate RECHAZANDO archivos rotos a proposito (y aceptando sanos).

    Los casos marcados (real) salieron de la biblioteca de verdad y en su momento
    ROMPIERON el clasificador: 'lat' aceptado como latino cuando tambien significa
    latin de verdad, y 'zxx' (sin dialogo) reportado como faltante de doblaje.
    """
    cases = [
        ("solo ingles",                 [("eng", "English")],                    "SIN_ESPANOL"),
        ("ingles + frances (MULTi)",    [("eng", ""), ("fre", "VFF")],           "SIN_ESPANOL"),
        ("sin ningun tag",              [("", "")],                              "SOSPECHOSO"),
        ("und con title espanol",       [("und", "Espanol Latino")],             "SOSPECHOSO"),
        ("mis + ingles",                [("eng", ""), ("mis", "")],              "SOSPECHOSO"),
        ("tag por + title latino",      [("por", "Espanol Latino")],             "SOSPECHOSO"),
        ("spa pero title castellano",   [("spa", "Castellano")],                 "REVISAR_TAG"),
        ("latino sano (spa)",           [("eng", ""), ("spa", "Espanol Latino")], "OK"),
        ("latino sano (es-MX)",         [("es-MX", "")],                         "OK"),
        # --- casos tomados de la biblioteca real ---
        ("(real) lat+eng The Faculty",  [("lat", ""), ("eng", "")],              "SOSPECHOSO"),
        ("(real) zxx Primal sin dialogo", [("zxx", "Ambientalista")],            "NO_APLICA"),
        ("(real) arc+lat Passion",      [("arc", "Arameo"), ("lat", "Latin")],   "SOSPECHOSO"),
    ]
    ok = True
    with tempfile.TemporaryDirectory() as d:
        for i, (name, tracks, expected) in enumerate(cases):
            p = make_sample(d, f"t{i}.mkv", tracks)
            got, detail = classify(p)
            good = got == expected
            ok = ok and good
            print(f"  [{'PASA' if good else 'FALLA'}] {name:<32} esperado={expected:<12} obtuvo={got:<12} {detail}")
    print("SELF-TEST: " + ("todo verde" if ok else "HAY FALLOS"))
    return 0 if ok else 1
