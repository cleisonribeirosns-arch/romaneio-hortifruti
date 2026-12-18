import base64
from datetime import date, datetime, time, timedelta
import time as time_module
import io
import os
import sqlite3
import pandas as pd
from PIL import Image
import streamlit as st
import streamlit.components.v1 as components
from streamlit_drawable_canvas import st_canvas
from zoneinfo import ZoneInfo
import hashlib
import json
import uuid
import re
import unicodedata
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
from urllib.parse import quote
from bi_support import build_product_options_query, build_receipt_summary_queries, pagination_bounds

def _nome_arquivo_seguro(valor, padrao="anexo"):
    texto = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode("ascii")
    texto = os.path.basename(texto)
    texto = re.sub(r"[^A-Za-z0-9._-]+", "_", texto).strip("._ ")
    return (texto[:180] or padrao)

def _caminho_upload_seguro(prefixo, nome_original):
    diretorio_uploads = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
    os.makedirs(diretorio_uploads, exist_ok=True)
    prefixo_seguro = _nome_arquivo_seguro(prefixo, "SEM_REF")
    nome_seguro = _nome_arquivo_seguro(nome_original)
    nome_final = f"{prefixo_seguro}_{nome_seguro}"
    caminho_absoluto = os.path.join(diretorio_uploads, nome_final)
    return caminho_absoluto, os.path.join("uploads", nome_final)

def _resolver_caminho_upload(caminho):
    if not caminho:
        return ""
    if os.path.isabs(caminho):
        return caminho
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), caminho)

# ---------------------------------------------------------
# SISTEMA DE SEGURANÇA E HASH DE SENHAS
# ---------------------------------------------------------
# Leitor de código de barras pela câmera do navegador (Chrome/Android, em HTTPS).
_CAMERA_BARCODE_COMPONENT = None
_CAMERA_BARCODE_ERROR = ""
try:
    if hasattr(st, "components") and hasattr(st.components, "v2"):
        _CAMERA_BARCODE_COMPONENT = st.components.v2.component(
            name="horticontrol_camera_barcode_scanner",
            html="""<div class="barcode-scanner"><video autoplay playsinline muted></video><div class="scanner-actions"><button class="start-scan" type="button">📷 Abrir câmera e escanear</button><button class="stop-scan" type="button" hidden>Parar</button></div><div class="scanner-status">Aponte a câmera para o código de barras.</div></div>""",
            css="""
.barcode-scanner{font-family:var(--st-font);color:var(--st-text-color)}
.barcode-scanner video{display:none;width:100%;max-height:260px;object-fit:cover;border-radius:8px;background:#111}
.barcode-scanner.active{position:fixed;inset:0;z-index:999999;background:#090909;display:flex;flex-direction:column;justify-content:center;box-sizing:border-box;padding:20px;color:#fff}
.barcode-scanner.active video{display:block;width:100%;height:70vh;max-height:none;object-fit:contain;border-radius:8px}
.barcode-scanner.active:after{content:"";position:absolute;left:9%;right:9%;top:38%;height:24%;border:2px solid #20d67a;border-radius:10px;pointer-events:none}
.scanner-actions{display:flex;gap:8px;margin:4px 0}
.barcode-scanner.active .scanner-actions{position:absolute;top:max(12px,env(safe-area-inset-top));right:16px;z-index:2}
.scanner-actions button{border:1px solid var(--st-primary-color);border-radius:8px;padding:10px 14px;background:#111;color:#fff;font:inherit;cursor:pointer}
.scanner-actions .start-scan{background:var(--st-primary-color);color:white}
.scanner-status{font-size:.95rem;opacity:.95}
.barcode-scanner.active .scanner-status{text-align:center;color:#fff;font-size:1rem;margin-top:18px}""",
            js="""
export default function({parentElement,setTriggerValue}){
const root=parentElement.querySelector('.barcode-scanner');
const video=root.querySelector('video');
const start=root.querySelector('.start-scan');
const stop=root.querySelector('.stop-scan');
const status=root.querySelector('.scanner-status');
let stream=null, controls=null, active=false, completed=false;
const zxingReady=import('https://cdn.jsdelivr.net/npm/@zxing/browser@0.1.5/+esm');
function stopReader(){active=false;if(controls){controls.stop();controls=null}if(stream){stream.getTracks().forEach(track=>track.stop());stream=null}video.pause();video.srcObject=null;root.classList.remove('active');start.hidden=false;start.disabled=false;stop.hidden=true;}
function explicarFalhaCamera(e){
  const nome=e&&e.name?e.name:'';
  if(!window.isSecureContext)return 'A página não está em contexto HTTPS seguro. Abra o app pelo endereço HTTPS.';
  if(nome==='NotAllowedError'||nome==='SecurityError')return 'Permissão da câmera negada pelo navegador interno. Habilite Câmera/Vídeo nas configurações do WebIntoApp e nas permissões do Android.';
  if(nome==='NotFoundError'||nome==='DevicesNotFoundError')return 'Nenhuma câmera foi encontrada neste aparelho.';
  if(nome==='NotReadableError'||nome==='TrackStartError')return 'A câmera está ocupada por outro aplicativo ou bloqueada pelo sistema. Feche outros apps que usam a câmera e tente novamente.';
  if(nome==='OverconstrainedError')return 'A câmera do aparelho não aceitou a resolução solicitada. Tente novamente ou use o leitor em outro navegador.';
  if(nome==='TypeError')return 'A WebView não disponibilizou a API de câmera; confirme se o WebIntoApp permite acesso à câmera.';
  return (e&&e.message?e.message:String(e));
}
start.onclick=async()=>{
  start.disabled=true;
  status.textContent='Solicitando acesso à câmera...';
  try{
    if(!navigator.mediaDevices||!navigator.mediaDevices.getUserMedia)throw new Error('A WebView não disponibilizou acesso à câmera.');
    stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:'environment'},width:{ideal:1280},height:{ideal:720}},audio:false});
    video.muted=true;video.autoplay=true;video.playsInline=true;video.srcObject=stream;
    await video.play();
    if(!video.videoWidth)throw new Error('A câmera abriu, mas não iniciou o vídeo. Confira as permissões de vídeo do WebIntoApp.');
    root.classList.add('active');start.hidden=true;stop.hidden=false;active=true;completed=false;
    status.textContent='Carregando o leitor...';
    const ZX=await zxingReady;
    const reader=new ZX.BrowserMultiFormatReader();
    controls=await reader.decodeFromVideoElement(video,(result,error,readerControls)=>{
      if(result&&!completed){completed=true;const code=result.getText();status.textContent='Código lido: '+code;setTriggerValue('scanned',code);if(readerControls)readerControls.stop();stopReader();}
    });
    if(active)status.textContent='Aponte a câmera para o código de barras e aguarde a leitura.';
  }catch(e){status.textContent='Falha na leitura: '+explicarFalhaCamera(e);stopReader();}
};
stop.onclick=()=>{status.textContent='Leitura pausada.';stopReader();};
return()=>{stopReader();};
}
""",
        )
except Exception as _camera_barcode_exc:
    _CAMERA_BARCODE_COMPONENT = None
    _CAMERA_BARCODE_ERROR = str(_camera_barcode_exc)

def _render_camera_barcode_scanner(component_key, on_scanned_change):
    if _CAMERA_BARCODE_COMPONENT is None:
        st.warning(f"Leitor de câmera indisponível. Streamlit carregado: {st.__version__}. Componentes v2: {hasattr(st.components, 'v2')}. Erro ao iniciar: {_CAMERA_BARCODE_ERROR or 'API v2 não encontrada'}. Atualize o Streamlit e reinicie o app; o navegador deve permitir acesso à câmera em HTTPS.")
        return None
    return _CAMERA_BARCODE_COMPONENT(key=component_key, default={"scanned": ""}, on_scanned_change=on_scanned_change)

def gerar_hash_senha(senha: str) -> str:
    salt = "SuperNovaHortiControlSalt2026"
    return hashlib.sha256((salt + senha).encode('utf-8')).hexdigest()

def verificar_senha(senha_digitada: str, senha_banco: str) -> bool:
    if senha_banco == senha_digitada:  
        return True
    return gerar_hash_senha(senha_digitada) == senha_banco

# ---------------------------------------------------------
# FUNÇÕES DE ÍCONE, LOGO E BASE64
# ---------------------------------------------------------
def buscar_caminho_icone_app():
    candidatos = [
        "icone_app.jpg",
        "icone_app.jpeg",
        "icone_app.png",
        "icone_app.jpg.jpeg",
        "logo_romaneio.png.jpg",
        "logo_romaneio.png",
        "logo_romaneio.jpg",
        "logo.png",
        "logo.jpg",
    ]
    for nome in candidatos:
        if os.path.exists(nome) and os.path.isfile(nome):
            return nome
    return None

def buscar_caminho_logo_empresa():
    candidatos_logo = [
        "logo_romaneio.png",
        "logo_romaneio.jpg",
        "logo_romaneio.png.jpg",
        "logo.png",
        "logo.jpg",
        "logo.jpeg",
        "tela de login padrao.jpeg",
        "tela de login padrao.jpg",
        "tela de login padrao.png",
    ]
    for nome in candidatos_logo:
        if os.path.exists(nome) and os.path.isfile(nome):
            return nome

    if os.path.exists("."):
        for arq in os.listdir("."):
            baixo = arq.lower()
            if os.path.isfile(arq) and "logo" in baixo and "icone" not in baixo:
                if baixo.endswith((".png", ".jpg", ".jpeg")):
                    return arq
    return None


def buscar_caminho_logo():
    logo_emp = buscar_caminho_logo_empresa()
    if logo_emp:
        return logo_emp
    return buscar_caminho_icone_app()

def obter_arquivo_b64_e_mime(caminho_imagem):
    if not caminho_imagem or not os.path.exists(caminho_imagem):
        return "", "image/jpeg"
    try:
        ext = os.path.splitext(caminho_imagem)[1].lower()
        mime = "image/png" if ext == ".png" else "image/jpeg"
        with open(caminho_imagem, "rb") as f_img:
            b64_str = base64.b64encode(f_img.read()).decode("utf-8")
        return b64_str, mime
    except Exception:
        return "", "image/jpeg"

# ---------------------------------------------------------
# CONFIGURAÇÃO DE PÁGINA (ÍCONE E TÍTULO PERSONALIZADOS)
# ---------------------------------------------------------
icone_path_global = buscar_caminho_icone_app()
icone_pagina = "📦"
if icone_path_global:
    try:
        icone_pagina = Image.open(icone_path_global)
    except Exception:
        icone_pagina = "📦"

st.set_page_config(
    page_title="HortiControl - Supernova",
    page_icon=icone_pagina,
    layout="wide",
    initial_sidebar_state="expanded"
)

# Identificador persistente deste navegador/aparelho. Não identifica a pessoa;
# permite guardar preferências locais no banco mesmo após trocar de usuário.
try:
    _device_id = str(st.query_params.get("hc_device", "")).strip()
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", _device_id):
        _device_id = str(uuid.uuid4())
        st.query_params["hc_device"] = _device_id
except Exception:
    _device_id = st.session_state.get("_hc_device_id") or str(uuid.uuid4())
    st.session_state["_hc_device_id"] = _device_id

@st.cache_data(show_spinner=False)
def obter_logo_transparente_b64(caminho_imagem):
    if not caminho_imagem or not os.path.exists(caminho_imagem):
        return ""
    try:
        from PIL import ImageDraw, ImageFilter
        img = Image.open(caminho_imagem).convert("RGBA")
        w, h = img.size
        px = img.load()

        # Amostra a cor média dos 4 cantos para identificar o fundo externo
        cantos = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
        bg_r = sum(c[0] for c in cantos) / 4.0
        bg_g = sum(c[1] for c in cantos) / 4.0
        bg_b = sum(c[2] for c in cantos) / 4.0

        visitado = set()
        fila = []
        for x in range(w):
            fila.append((x, 0))
            fila.append((x, h - 1))
        for y in range(h):
            fila.append((0, y))
            fila.append((w - 1, y))
        for pt in fila:
            visitado.add(pt)

        while fila:
            cx, cy = fila.pop(0)
            r, g, b, a = px[cx, cy]
            dist_bg = ((r - bg_r) ** 2 + (g - bg_g) ** 2 + (b - bg_b) ** 2) ** 0.5
            eh_claro_neutro = (r > 130 and g > 130 and b > 130 and (max(r, g, b) - min(r, g, b)) < 55)
            if a == 0 or dist_bg < 95 or eh_claro_neutro:
                px[cx, cy] = (255, 255, 255, 0)
                for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
                    if 0 <= nx < w and 0 <= ny < h and (nx, ny) not in visitado:
                        visitado.add((nx, ny))
                        fila.append((nx, ny))

        # Remove ilhas/fragmentos soltos pequenos desconectados do ícone principal
        alpha = img.getchannel("A")
        apx = alpha.load()
        comp_vis = set()
        componentes = []
        for yy in range(h):
            for xx in range(w):
                if apx[xx, yy] > 20 and (xx, yy) not in comp_vis:
                    q = [(xx, yy)]
                    comp_vis.add((xx, yy))
                    pts = []
                    while q:
                        qx, qy = q.pop(0)
                        pts.append((qx, qy))
                        for nx, ny in ((qx + 1, qy), (qx - 1, qy), (qx, qy + 1), (qx, qy - 1)):
                            if 0 <= nx < w and 0 <= ny < h and apx[nx, ny] > 20 and (nx, ny) not in comp_vis:
                                comp_vis.add((nx, ny))
                                q.append((nx, ny))
                    componentes.append(pts)

        if componentes:
            maior_comp = set(max(componentes, key=len))
            for yy in range(h):
                for xx in range(w):
                    if (xx, yy) not in maior_comp:
                        px[xx, yy] = (255, 255, 255, 0)

        bbox = img.getbbox()
        if bbox:
            img = img.crop(bbox)
        cw, ch = img.size
        # Aplica recorte arredondado interno de segurança para eliminar halos brancos nas bordas
        margem = max(6, int(min(cw, ch) * 0.03))
        raio = max(18, int(min(cw, ch) * 0.20))
        mask = Image.new("L", (cw, ch), 0)
        draw = ImageDraw.Draw(mask)
        draw.rounded_rectangle([(margem, margem), (cw - 1 - margem, ch - 1 - margem)], radius=raio, fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=1))
        img_limpa = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        img_limpa.paste(img, (0, 0), mask=mask)

        buffered = io.BytesIO()
        img_limpa.save(buffered, format="PNG")
        return base64.b64encode(buffered.getvalue()).decode("utf-8")
    except Exception:
        return ""

logo_path_global = buscar_caminho_logo()
logo_b64_global_overlay = obter_logo_transparente_b64(logo_path_global) if logo_path_global else ""

# ---------------------------------------------------------
# CSS GLOBAL & ESTILO DA TELA DE TRANSIÇÃO COM A LOGO CORRIGIDA
# ---------------------------------------------------------
st.markdown(f"""
<style>
#MainMenu {{visibility: hidden;}}
footer {{visibility: hidden;}}
header {{visibility: hidden;}}
.stDeployButton {{display:none;}}
[data-testid="stToolbar"] {{display: none !important;}}

/* Overlay de transição robusto com a logo centralizada */
.supernova-transition-overlay {{
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    background: rgba(14, 20, 12, 0.95);
    position: fixed;
    top: 0;
    left: 0;
    width: 100vw;
    height: 100vh;
    z-index: 999999;
    color: #FFFFFF;
    font-family: sans-serif;
}}
.supernova-logo-pulse {{
    display: block;
    width: 120px;
    height: 120px;
    max-width: 90vw;
    max-height: 22vh;
    object-fit: contain;
    object-position: center;
    border-radius: 0 !important;
    overflow: visible;
    margin: 0 auto 20px;
    animation: pulseLogo 1.2s infinite ease-in-out;
    filter: drop-shadow(0px 15px 25px rgba(0,0,0,0.85)) drop-shadow(0px 5px 10px rgba(0,200,0,0.35));
}}
@keyframes pulseLogo {{
    0% {{ transform: scale(0.95); opacity: 0.8; }}
    50% {{ transform: scale(1.1); opacity: 1; }}
    100% {{ transform: scale(0.95); opacity: 0.8; }}
}}
</style>
""", unsafe_allow_html=True)

# Script JS para acionar a transição visual ao clicar em abas (pastas) e botões no frontend
img_tag_js = f'<img src="data:image/png;base64,{logo_b64_global_overlay}" class="supernova-logo-pulse" />' if logo_b64_global_overlay else '<div style="font-size: 40px; margin-bottom: 20px;">📦</div>'
components.html(f"""
<script>
(function() {{
    const parentDoc = window.parent.document;
    if (parentDoc.getElementById('supernova-js-transition-hook')) return;
    const marker = parentDoc.createElement('div');
    marker.id = 'supernova-js-transition-hook';
    marker.style.display = 'none';
    parentDoc.body.appendChild(marker);

    function dispararOverlayJS(texto) {{
        let existing = parentDoc.getElementById('supernova-dynamic-overlay');
        if (existing) existing.remove();
        const ov = parentDoc.createElement('div');
        ov.id = 'supernova-dynamic-overlay';
        ov.className = 'supernova-transition-overlay';
        ov.innerHTML = `{img_tag_js}<h3 style="color: #FFFFFF; font-weight: 600; letter-spacing: 0.5px;">${{texto}}</h3>`;
        parentDoc.body.appendChild(ov);
        setTimeout(() => {{
            if (ov && ov.parentNode) ov.remove();
        }}, 120);
    }}

    parentDoc.addEventListener('click', function(e) {{
        const tabBtn = e.target.closest('button[data-baseweb="tab"]');
        if (tabBtn) {{
            const label = tabBtn.innerText ? tabBtn.innerText.trim() : 'aba';
            dispararOverlayJS('Carregando ' + label + '...');
            return;
        }}
        const actionBtn = e.target.closest('button[kind="primary"], button[kind="secondary"]');
        if (actionBtn) {{
            const txt = actionBtn.innerText ? actionBtn.innerText.trim() : '';
            if (txt && !txt.includes('Descarregar') && !txt.includes('Baixar')) {{
                dispararOverlayJS('Processando...');
            }}
        }}
    }}, true);

    // Enter searches product text as typed; in other forms it moves to the next field.
    parentDoc.addEventListener('keydown', function(e) {{
        if (e.key !== 'Enter' || e.isComposing || e.shiftKey) return;
        const input = e.target;
        if (!(input instanceof parentDoc.defaultView.HTMLInputElement) || input.disabled) return;
        const form = input.closest('form');
        if (!form) return;
        const label = (input.getAttribute('aria-label') || '').toLowerCase();
        if (label.includes('buscar produto')) {{
            e.preventDefault();
            const submit = form.querySelector('button[type="submit"]');
            if (submit) submit.click();
            return;
        }}
        const fields = Array.from(form.querySelectorAll('input:not([type="hidden"]):not([disabled]), textarea:not([disabled]), select:not([disabled])'))
            .filter(el => el.offsetParent !== null && el.type !== 'file' && el.type !== 'submit' && el.type !== 'button');
        const index = fields.indexOf(input);
        if (index >= 0 && index < fields.length - 1) {{
            e.preventDefault();
            fields[index + 1].focus();
        }}
    }}, true);
}})();
</script>
""", height=0)

def spinner_supernova(mensagem="Processando transição...", duracao_minima=0.0):
    # Componente visual personalizado garantindo a exibição da transição com a logo
    img_tag = f'<img src="data:image/png;base64,{logo_b64_global_overlay}" class="supernova-logo-pulse" />' if logo_b64_global_overlay else '<div style="font-size: 40px; margin-bottom: 20px;">📦</div>'
    
    placeholder = st.empty()
    placeholder.markdown(f"""
    <div class="supernova-transition-overlay">
        {img_tag}
        <h3 style="color: #FFFFFF; font-weight: 600; letter-spacing: 0.5px;">{mensagem}</h3>
    </div>
    """, unsafe_allow_html=True)
    
    class SpinnerContext:
        def __init__(self):
            self.start_time = time_module.time()
        def __enter__(self):
            return self
        def __exit__(self, exc_type, exc_val, exc_tb):
            elapsed = time_module.time() - self.start_time
            if elapsed < duracao_minima:
                time_module.sleep(duracao_minima - elapsed)
            placeholder.empty()
            
    return SpinnerContext()



# ---------------------------------------------------------
# CSS MOBILE / WEBVIEW (CORREÇÃO DE FONTES E CONTRASTE NO APP)
# ---------------------------------------------------------
st.markdown("""
<style>
html, body, .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"] {
    -webkit-text-size-adjust: 100% !important;
    text-size-adjust: 100% !important;
    overscroll-behavior-y: none !important;
    opacity: 1 !important;
    visibility: visible !important;
}

/* Garante legibilidade, tamanho e contraste das fontes no WebView Android */
.stApp,
.stApp p,
.stApp label,
.stApp li,
[data-testid="stMarkdownContainer"] p,
[data-testid="stMarkdownContainer"] span,
[data-testid="stMarkdownContainer"] li,
[data-testid="stWidgetLabel"] p,
[data-testid="stWidgetLabel"] label,
[data-testid="stWidgetLabel"] span {
    font-size: 15px !important;
    line-height: 1.45 !important;
    opacity: 1 !important;
    visibility: visible !important;
}

.stApp h1, [data-testid="stHeading"] h1 {
    font-size: 1.65rem !important;
    line-height: 1.25 !important;
    font-weight: 700 !important;
    opacity: 1 !important;
}

.stApp h2, [data-testid="stHeading"] h2 {
    font-size: 1.35rem !important;
    line-height: 1.25 !important;
    font-weight: 700 !important;
    opacity: 1 !important;
}

.stApp h3, [data-testid="stHeading"] h3 {
    font-size: 1.15rem !important;
    line-height: 1.3 !important;
    font-weight: 700 !important;
    opacity: 1 !important;
}

/* Campos, selects e botões com texto sempre legível no APK */
[data-testid="stExpander"] summary,
[data-testid="stExpander"] summary span,
[data-testid="stExpander"] summary p,
[data-testid="stRadio"] label,
[data-testid="stRadio"] label p,
[data-testid="stRadio"] label span,
[data-baseweb="select"] > div,
[data-baseweb="select"] span,
input, textarea,
.stApp button,
.stApp button p,
.stApp button span {
    font-size: 15px !important;
    opacity: 1 !important;
    visibility: visible !important;
}

.stApp button {
    min-height: 44px !important;
    font-weight: 600 !important;
}

/* Menu principal: opções maiores e em negrito */
[data-testid="stRadio"] > div[role="radiogroup"] label,
[data-testid="stRadio"] > div[role="radiogroup"] label p,
[data-testid="stRadio"] > div[role="radiogroup"] label span {
    font-size: 21px !important;
    font-weight: 700 !important;
}
[data-testid="stRadio"] > div[role="radiogroup"] label {
    padding: 9px 12px !important;
}

@media (max-width: 768px) {
    .stApp .main .block-container {
        padding-left: 0.75rem !important;
        padding-right: 0.75rem !important;
        padding-top: 0.7rem !important;
    }

    .stApp h1, [data-testid="stHeading"] h1 {
        font-size: 1.35rem !important;
    }

    .stApp h2, [data-testid="stHeading"] h2 {
        font-size: 1.15rem !important;
    }

    .stApp h3, [data-testid="stHeading"] h3 {
        font-size: 1.05rem !important;
    }
}
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------
# TEMA CLARO / ESCURO AUTOMÁTICO POR DISPOSITIVO (PRESERVANDO PLANO DE FUNDO)
# ---------------------------------------------------------
st.markdown("""
<style>
html[data-theme="dark"] .stApp input, html[data-theme="dark"] .stApp textarea,
.stApp[data-theme="dark"] input, .stApp[data-theme="dark"] textarea,
body[data-theme="dark"] .stApp input, body[data-theme="dark"] .stApp textarea,
html[data-theme="dark"] .stApp [data-baseweb="select"] > div,
[data-theme="dark"] .stApp input, [data-theme="dark"] .stApp textarea,
[data-theme="dark"] .stApp [data-baseweb="select"] > div {
 background-color:#343a40 !important;color:#fff !important;-webkit-text-fill-color:#fff !important;border-color:#687078 !important;
}
html[data-theme="light"] .stApp input, html[data-theme="light"] .stApp textarea,
.stApp[data-theme="light"] input, .stApp[data-theme="light"] textarea,
body[data-theme="light"] .stApp input, body[data-theme="light"] .stApp textarea,
html[data-theme="light"] .stApp [data-baseweb="select"] > div,
[data-theme="light"] .stApp input, [data-theme="light"] .stApp textarea,
[data-theme="light"] .stApp [data-baseweb="select"] > div {
 background-color:#fff !important;color:#202124 !important;-webkit-text-fill-color:#202124 !important;border-color:#aeb4ba !important;
}
.stApp input::placeholder,.stApp textarea::placeholder{color:inherit !important;opacity:.65 !important;-webkit-text-fill-color:inherit !important}
.stApp [data-baseweb="select"] input{background-color:transparent !important}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# CONTRASTE DOS CAMPOS NO CELULAR — PADRÃO CINZA-ESCURO
# ---------------------------------------------------------
st.markdown("""
<style>
@media (max-width: 768px) {
  .stApp input:not([type="checkbox"]):not([type="radio"]),
  .stApp textarea,
  .stApp [data-baseweb="select"] > div,
  .stApp [data-baseweb="input"] > div,
  .stApp [data-baseweb="textarea"] > div {
    background-color: #343a40 !important;
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
    border-color: #687078 !important;
    box-shadow: none !important;
  }
  .stApp [data-baseweb="select"] input,
  .stApp [data-baseweb="input"] input,
  .stApp [data-baseweb="textarea"] textarea {
    background-color: transparent !important;
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
  }
  .stApp input::placeholder, .stApp textarea::placeholder {
    color: #d0d4d8 !important;
    -webkit-text-fill-color: #d0d4d8 !important;
    opacity: 1 !important;
  }
  /* Botões de navegação e ações: não permitir texto branco sobre botão branco */
  .stApp [data-testid="stButton"] button,
  .stApp [data-testid="stDownloadButton"] button,
  .stApp button[kind="secondary"],
  .stApp button[data-testid*="baseButton-secondary"] {
    background-color: #343a40 !important;
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
    border: 1px solid #687078 !important;
    opacity: 1 !important;
  }
  .stApp [data-testid="stButton"] button p,
  .stApp [data-testid="stButton"] button span,
  .stApp [data-testid="stDownloadButton"] button p,
  .stApp [data-testid="stDownloadButton"] button span {
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
  }
  /* Campo de data digitável da Troca: aplicar cor no input real */
  input[aria-label="Data da Operação"],
  input[placeholder=""],
  .stApp input[aria-label*="Data da Operação"] {
    background: #343a40 !important; background-color: #343a40 !important;
    color: #ffffff !important; -webkit-text-fill-color: #ffffff !important;
    border: 1px solid #687078 !important; opacity: 1 !important;
  }
  /* Campo de data no iOS/Android: manter valor e calendário legíveis */
  .stApp [data-testid="stDateInput"],
  .stApp [data-testid="stDateInput"] > div,
  .stApp [data-testid="stDateInput"] [data-baseweb="input"],
  .stApp [data-testid="stDateInput"] [data-baseweb="input"] > div,
  .stApp [data-testid="stDateInput"] input,
  .stApp [data-testid="stDateInput"] input[type="text"],
  .stApp input[type="date"] {
    background: #343a40 !important;
    background-color: #343a40 !important;
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
    color-scheme: dark !important;
    border-color: #687078 !important;
    opacity: 1 !important;
  }
  .stApp [data-testid="stDateInput"] * {
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
  }
  .stApp [data-testid="stDateInput"] [data-baseweb="input"] div {
    background-color: #343a40 !important;
  }
  .stApp [data-testid="stDateInput"] input::-webkit-datetime-edit,
  .stApp [data-testid="stDateInput"] input::-webkit-datetime-edit-fields-wrapper,
  .stApp [data-testid="stDateInput"] input::-webkit-datetime-edit-text,
  .stApp [data-testid="stDateInput"] input::-webkit-datetime-edit-month-field,
  .stApp [data-testid="stDateInput"] input::-webkit-datetime-edit-day-field,
  .stApp [data-testid="stDateInput"] input::-webkit-datetime-edit-year-field {
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
  }
  .stApp [data-testid="stDateInput"] svg { fill: #ffffff !important; }
  .stApp [data-baseweb="select"] svg { fill: #ffffff !important; }
  /* Alertas de login e validação: texto sempre legível no celular */
  .stApp [data-testid="stAlert"],
  .stApp [data-testid="stAlert"] > div,
  .stApp [data-testid="stAlert"] [data-testid="stAlertContent"],
  .stApp [data-testid="stAlert"] [data-testid="stMarkdownContainer"] {
    background-color: #432126 !important;
    color: #ffffff !important;
    border-color: #a34d5a !important;
  }
  .stApp [data-testid="stAlert"] p,
  .stApp [data-testid="stAlert"] span,
  .stApp [data-testid="stAlert"] div,
  .stApp [data-testid="stAlert"] li,
  .stApp [data-testid="stAlert"] strong {
    color: #ffffff !important;
    -webkit-text-fill-color: #ffffff !important;
    opacity: 1 !important;
  }
  .stApp [data-testid="stAlert"] svg { fill: #ffffff !important; color: #ffffff !important; }
}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------
# CONFIGURAÇÃO DE PWA (USANDO icone_app.jpg)
# ---------------------------------------------------------
icone_b64, icone_mime = obter_arquivo_b64_e_mime(icone_path_global)
icone_src_pwa = f"data:{icone_mime};base64,{icone_b64}" if icone_b64 else (icone_path_global or "icone_app.jpg")

pwa_manifest_json = json.dumps({
    "name": "HortiControl Supernova",
    "short_name": "HortiControl",
    "start_url": ".",
    "display": "standalone",
    "background_color": "#0E140C",
    "theme_color": "#2E7D32",
    "icons": [
        {
            "src": icone_src_pwa,
            "sizes": "192x192",
            "type": icone_mime
        },
        {
            "src": icone_src_pwa,
            "sizes": "512x512",
            "type": icone_mime
        }
    ]
}, ensure_ascii=False)

pwa_manifest_code = f"""
<link rel="manifest" href="data:application/manifest+json;charset=utf-8,{pwa_manifest_json}">
<link rel="apple-touch-icon" sizes="180x180" href="{icone_src_pwa}">
<link rel="icon" type="{icone_mime}" href="{icone_src_pwa}">
<meta name="theme-color" content="#2E7D32">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="HortiControl">
"""
st.markdown(pwa_manifest_code, unsafe_allow_html=True)

import plotly.express as px
import plotly.graph_objects as go
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    Image as RLImage,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

try:
    from plyer import notification
    HAS_PLYER = True
except ImportError:
    HAS_PLYER = False

try:
    import psycopg2
    import psycopg2.extras
    HAS_POSTGRES = True
except ImportError:
    HAS_POSTGRES = False

# ---------------------------------------------------------
# FUNÇÕES DE CONEXÃO, CONTINGÊNCIA (NEON -> SUPABASE) E SINCRONIZAÇÃO AUTOMÁTICA
# ---------------------------------------------------------
def _obter_urls_postgres():
    if not HAS_POSTGRES or "database" not in st.secrets:
        return None, None
    db_sec = st.secrets["database"]
    neon_url = str(db_sec.get("db_url", "")).strip() or None
    supabase_url = (
        str(db_sec.get("backup_db_url", "")).strip()
        or str(db_sec.get("supabase_url", "")).strip()
        or str(db_sec.get("supabase_db_url", "")).strip()
        or None
    )
    return neon_url, supabase_url


import threading as _threading
import functools as _functools

# Estado compartilhado entre TODAS as sessões do servidor (não é session_state).
_CB = {"neon_ate": 0.0, "sup_pronto_ate": 0.0}          # disjuntor do Neon / preparo da reserva
_ESTADO_DADOS = {"ultimo_ok": {}, "desatualizado": {}}  # últimas leituras boas e o que está sendo exibido "velho"
_FILA_CHAT = {"itens": [], "lock": _threading.Lock(), "ultima_falha": 0.0}


def _fallback_ultimo_valor_bom(func):
    """Se o banco falhar ao recarregar, devolve a última leitura boa em vez de derrubar a tela."""
    @_functools.wraps(func)
    def _wrapper(*args, **kwargs):
        chave = (func.__name__, repr(args), repr(sorted(kwargs.items())))
        try:
            resultado = func(*args, **kwargs)
            _ESTADO_DADOS["ultimo_ok"][chave] = resultado
            _ESTADO_DADOS["desatualizado"].pop(chave, None)
            return resultado
        except Exception:
            if chave in _ESTADO_DADOS["ultimo_ok"]:
                _ESTADO_DADOS["desatualizado"][chave] = time_module.time()
                return _ESTADO_DADOS["ultimo_ok"][chave]
            raise
    return _wrapper


def _conectar_pg_direto(url, timeout=15, tentativas=2):
    inicio = time_module.perf_counter()
    ultimo_erro = None
    for _ in range(tentativas):
        try:
            conn = psycopg2.connect(url, connect_timeout=timeout)
            duracao_ms = (time_module.perf_counter() - inicio) * 1000
            if duracao_ms >= 500:
                print(f"[PERF] PostgreSQL connect: {duracao_ms:.0f} ms")
            return conn
        except Exception as e:
            ultimo_erro = e
            time_module.sleep(0.8)
    duracao_ms = (time_module.perf_counter() - inicio) * 1000
    print(f"[PERF] PostgreSQL connect falhou após {duracao_ms:.0f} ms ({tentativas} tentativa(s))")
    raise ultimo_erro


def _garantir_indices_bi(cursor):
    indices = (
        "CREATE INDEX IF NOT EXISTS idx_romaneio_itens_romaneio_id ON romaneio_itens (romaneio_id)",
        "CREATE INDEX IF NOT EXISTS idx_troca_itens_troca_id ON troca_avarias_itens (troca_id)",
        "CREATE INDEX IF NOT EXISTS idx_baixas_nf_entrada_norm ON baixas_avarias (TRIM(nf_b_entrada))",
        "CREATE INDEX IF NOT EXISTS idx_bonificacoes_nota_loja_norm ON bonificacoes (TRIM(numero_nota), UPPER(TRIM(loja)))",
    )
    for indice, sql in enumerate(indices):
        savepoint = f"criar_indice_bi_{indice}"
        cursor.execute(f"SAVEPOINT {savepoint}")
        try:
            cursor.execute(sql)
        except Exception as erro:
            cursor.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            cursor.execute(f"RELEASE SAVEPOINT {savepoint}")
            print(f"[PERF] Índice BI não criado ({sql.split()[5]}): {erro}")
        else:
            cursor.execute(f"RELEASE SAVEPOINT {savepoint}")


def _garantir_schema_postgres(conn):
    cursor = conn.cursor()
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS usuarios (
        id SERIAL PRIMARY KEY,
        nome VARCHAR(255) NOT NULL,
        login VARCHAR(255) UNIQUE NOT NULL,
        senha VARCHAR(255) NOT NULL,
        perfil VARCHAR(255) NOT NULL,
        tema_bg VARCHAR(255) DEFAULT 'Logomarca Oficial Supernova',
        notif_desktop INTEGER DEFAULT 0,
        custom_bg_b64 TEXT
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS wallpapers (
        id SERIAL PRIMARY KEY,
        nome VARCHAR(255) UNIQUE NOT NULL,
        b64_dados TEXT NOT NULL
    )
    """)
    for alt_sql in [
        "ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS tema_bg VARCHAR(255) DEFAULT 'Logomarca Oficial Supernova'",
        "ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS notif_desktop INTEGER DEFAULT 0",
        "ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS custom_bg_b64 TEXT",
        "ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS loja_atribuida VARCHAR(255) DEFAULT ''",
    ]:
        try:
            cursor.execute(alt_sql)
        except Exception:
            pass

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS produtos (
        id SERIAL PRIMARY KEY,
        codigo_barras VARCHAR(255),
        codigo_produto VARCHAR(255) UNIQUE,
        nome VARCHAR(255) UNIQUE NOT NULL,
        unidade_padrao VARCHAR(50) NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS fornecedores (
        id SERIAL PRIMARY KEY,
        codigo_fornecedor VARCHAR(255) UNIQUE,
        cnpj VARCHAR(255),
        nome VARCHAR(255) UNIQUE NOT NULL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS romaneios (
        id SERIAL PRIMARY KEY,
        numero_romaneio VARCHAR(255) UNIQUE NOT NULL,
        loja VARCHAR(255) NOT NULL,
        loja_origem VARCHAR(255),
        loja_destino VARCHAR(255),
        data_recebimento VARCHAR(50) NOT NULL,
        fornecedor VARCHAR(255),
        codigo_fornecedor VARCHAR(255),
        telefone_fornecedor VARCHAR(255),
        conferente VARCHAR(255) NOT NULL,
        pagamento_a_vista VARCHAR(50) NOT NULL,
        data_pagamento VARCHAR(50),
        caminho_foto TEXT,
        assinatura_conferente TEXT,
        assinatura_entregador TEXT,
        status_nota VARCHAR(50) DEFAULT 'Pendente',
        tipo_operacao VARCHAR(50) DEFAULT 'Compra',
        observacoes TEXT,
        foto_b64 TEXT,
        ass_conf_b64 TEXT,
        ass_ent_b64 TEXT
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS romaneio_itens (
        id SERIAL PRIMARY KEY,
        romaneio_id INTEGER NOT NULL REFERENCES romaneios(id) ON DELETE CASCADE,
        produto VARCHAR(255) NOT NULL,
        quantidade REAL NOT NULL,
        unidade VARCHAR(50) NOT NULL,
        valor_unitario REAL,
        valor_total REAL
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS bonificacoes (
        id SERIAL PRIMARY KEY,
        numero_nota VARCHAR(255) NOT NULL,
        loja VARCHAR(255) NOT NULL,
        data_entrada VARCHAR(50) NOT NULL,
        valor_bonificacao REAL NOT NULL,
        status VARCHAR(100) NOT NULL,
        produto_hortifruti TEXT NOT NULL,
        caminho_anexo TEXT,
        tipo_bonificacao VARCHAR(100) DEFAULT 'Bonificação',
        anexo_b64 TEXT
    )
    """)
    cursor.execute("""
    CREATE TABLE IF NOT EXISTS baixas_avarias (
        id SERIAL PRIMARY KEY,
        loja_baixa VARCHAR(255) NOT NULL,
        data_baixa VARCHAR(50) NOT NULL,
        ref_bon_transferen VARCHAR(255) NOT NULL,
        nf_baixa TEXT,
        nf_b_entrada VARCHAR(255) NOT NULL,
        produto_hortifruti VARCHAR(255) NOT NULL,
        quantidade_kg_cx REAL NOT NULL,
        valor_total_avaria REAL NOT NULL,
        saldo_restante_nota REAL NOT NULL,
        saldo_total_disponivel REAL NOT NULL,
        nf_baixa_b64 TEXT
    )
    """)
    cursor.execute("""
            CREATE TABLE IF NOT EXISTS troca_avarias (
                id SERIAL PRIMARY KEY,
                numero_controle VARCHAR(100) UNIQUE NOT NULL,
                data_operacao VARCHAR(50) NOT NULL,
                setor_loja VARCHAR(255) NOT NULL,
                fornecedor VARCHAR(255) NOT NULL,
                conferente VARCHAR(255) NOT NULL,
                observacoes TEXT,
                assinatura_responsavel_b64 TEXT NOT NULL,
                assinatura_fornecedor_b64 TEXT NOT NULL,
                codigo_fornecedor VARCHAR(255),
                status VARCHAR(50) DEFAULT 'Troca pendente',
                foto_operacao_b64 TEXT,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
    """)
    cursor.execute("""
            CREATE TABLE IF NOT EXISTS troca_avarias_itens (
                id SERIAL PRIMARY KEY,
                troca_id INTEGER NOT NULL REFERENCES troca_avarias(id) ON DELETE CASCADE,
                codigo_produto VARCHAR(255),
                descricao_produto VARCHAR(500) NOT NULL,
                quantidade REAL NOT NULL,
                unidade VARCHAR(50) NOT NULL
            )
    """)
    for alt_sql2 in [
        "ALTER TABLE bonificacoes ADD COLUMN IF NOT EXISTS anexo_b64 TEXT",
        "ALTER TABLE bonificacoes ALTER COLUMN produto_hortifruti TYPE TEXT",
        "ALTER TABLE romaneios ADD COLUMN IF NOT EXISTS foto_b64 TEXT",
        "ALTER TABLE baixas_avarias ADD COLUMN IF NOT EXISTS nf_baixa_b64 TEXT",
        "ALTER TABLE troca_avarias ADD COLUMN IF NOT EXISTS codigo_fornecedor VARCHAR(255)",
        "ALTER TABLE troca_avarias ADD COLUMN IF NOT EXISTS status VARCHAR(50) DEFAULT 'Troca pendente'",
        "ALTER TABLE troca_avarias ADD COLUMN IF NOT EXISTS foto_operacao_b64 TEXT",
    ]:
        try:
            cursor.execute(alt_sql2)
        except Exception:
            pass

    _garantir_indices_bi(cursor)
    cursor.execute("SELECT 1 FROM usuarios WHERE login = %s", ("908",))
    if not cursor.fetchone():
        cursor.execute(
            "INSERT INTO usuarios (nome, login, senha, perfil, tema_bg, notif_desktop) VALUES (%s, %s, %s, %s, %s, %s)",
            ("Administrador", "908", gerar_hash_senha("0332"), "Gestor", "Logomarca Oficial Supernova", 0),
        )


def _garantir_tabelas_controle_contingencia(conn_reserva):
    cur = conn_reserva.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS _contingencia_sync_log (
        id SERIAL PRIMARY KEY,
        tabela VARCHAR(100) NOT NULL,
        chave_unica VARCHAR(500) NOT NULL,
        operacao VARCHAR(30) DEFAULT 'UPSERT',
        criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        sincronizado INTEGER DEFAULT 0,
        sincronizado_em TIMESTAMP NULL,
        UNIQUE(tabela, chave_unica)
    )
    """)
    conn_reserva.commit()


def _registrar_pendencia_contingencia(conn_reserva, tabela, chave_unica, operacao="UPSERT"):
    _garantir_tabelas_controle_contingencia(conn_reserva)
    cur = conn_reserva.cursor()
    cur.execute(
        """
        INSERT INTO _contingencia_sync_log (tabela, chave_unica, operacao, sincronizado, sincronizado_em, criado_em)
        VALUES (%s, %s, %s, 0, NULL, CURRENT_TIMESTAMP)
        ON CONFLICT (tabela, chave_unica) DO UPDATE SET
            operacao = EXCLUDED.operacao,
            sincronizado = 0,
            sincronizado_em = NULL,
            criado_em = CURRENT_TIMESTAMP
        """,
        (str(tabela), str(chave_unica), str(operacao)),
    )


def _sincronizar_reserva_para_principal(conn_neon, conn_supabase):
    """
    Sincroniza automaticamente (idempotente / sem duplicidade) os dados gravados
    no Supabase durante contingência de volta para o Neon assim que o Neon volta.
    """
    _garantir_schema_postgres(conn_neon)
    _garantir_schema_postgres(conn_supabase)
    _garantir_tabelas_controle_contingencia(conn_supabase)

    cur_sup = conn_supabase.cursor()
    cur_neon = conn_neon.cursor()

    cur_sup.execute(
        "SELECT id, tabela, chave_unica, operacao FROM _contingencia_sync_log WHERE sincronizado = 0 ORDER BY id ASC"
    )
    pendentes = cur_sup.fetchall()
    if not pendentes:
        return 0

    sincronizados_ids = []

    for log_id, tabela, chave_unica, operacao in pendentes:
        try:
            if tabela == "usuarios":
                cur_sup.execute(
                    "SELECT nome, login, senha, perfil, tema_bg, notif_desktop, custom_bg_b64 FROM usuarios WHERE login = %s",
                    (chave_unica,),
                )
                row = cur_sup.fetchone()
                if row:
                    cur_neon.execute(
                        """
                        INSERT INTO usuarios (nome, login, senha, perfil, tema_bg, notif_desktop, custom_bg_b64)
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (login) DO UPDATE SET
                            nome = EXCLUDED.nome,
                            senha = EXCLUDED.senha,
                            perfil = EXCLUDED.perfil,
                            tema_bg = EXCLUDED.tema_bg,
                            notif_desktop = EXCLUDED.notif_desktop,
                            custom_bg_b64 = EXCLUDED.custom_bg_b64
                        """,
                        row,
                    )

            elif tabela == "wallpapers":
                cur_sup.execute("SELECT nome, b64_dados FROM wallpapers WHERE nome = %s", (chave_unica,))
                row = cur_sup.fetchone()
                if row:
                    cur_neon.execute(
                        """
                        INSERT INTO wallpapers (nome, b64_dados)
                        VALUES (%s, %s)
                        ON CONFLICT (nome) DO UPDATE SET b64_dados = EXCLUDED.b64_dados
                        """,
                        row,
                    )

            elif tabela == "produtos":
                cur_sup.execute(
                    "SELECT codigo_barras, codigo_produto, nome, unidade_padrao FROM produtos WHERE nome = %s",
                    (chave_unica,),
                )
                row = cur_sup.fetchone()
                if row:
                    cur_neon.execute(
                        """
                        INSERT INTO produtos (codigo_barras, codigo_produto, nome, unidade_padrao)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (nome) DO UPDATE SET
                            codigo_barras = COALESCE(EXCLUDED.codigo_barras, produtos.codigo_barras),
                            codigo_produto = COALESCE(EXCLUDED.codigo_produto, produtos.codigo_produto),
                            unidade_padrao = EXCLUDED.unidade_padrao
                        """,
                        row,
                    )

            elif tabela == "fornecedores":
                cur_sup.execute(
                    "SELECT codigo_fornecedor, cnpj, nome FROM fornecedores WHERE nome = %s",
                    (chave_unica,),
                )
                row = cur_sup.fetchone()
                if row:
                    cur_neon.execute(
                        """
                        INSERT INTO fornecedores (codigo_fornecedor, cnpj, nome)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (nome) DO UPDATE SET
                            codigo_fornecedor = COALESCE(EXCLUDED.codigo_fornecedor, fornecedores.codigo_fornecedor),
                            cnpj = COALESCE(EXCLUDED.cnpj, fornecedores.cnpj)
                        """,
                        row,
                    )

            elif tabela == "romaneios":
                cur_sup.execute(
                    """
                    SELECT id, numero_romaneio, loja, loja_origem, loja_destino,
                           data_recebimento, fornecedor, codigo_fornecedor, telefone_fornecedor,
                           conferente, pagamento_a_vista, data_pagamento, caminho_foto,
                           assinatura_conferente, assinatura_entregador, status_nota,
                           tipo_operacao, observacoes, foto_b64, ass_conf_b64, ass_ent_b64
                    FROM romaneios WHERE numero_romaneio = %s
                    """,
                    (chave_unica,),
                )
                row = cur_sup.fetchone()
                if row:
                    sup_rom_id = row[0]
                    vals = row[1:]
                    cur_neon.execute(
                        """
                        INSERT INTO romaneios (
                            numero_romaneio, loja, loja_origem, loja_destino,
                            data_recebimento, fornecedor, codigo_fornecedor, telefone_fornecedor,
                            conferente, pagamento_a_vista, data_pagamento, caminho_foto,
                            assinatura_conferente, assinatura_entregador, status_nota,
                            tipo_operacao, observacoes, foto_b64, ass_conf_b64, ass_ent_b64
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (numero_romaneio) DO UPDATE SET
                            loja = EXCLUDED.loja,
                            loja_origem = EXCLUDED.loja_origem,
                            loja_destino = EXCLUDED.loja_destino,
                            data_recebimento = EXCLUDED.data_recebimento,
                            fornecedor = EXCLUDED.fornecedor,
                            codigo_fornecedor = EXCLUDED.codigo_fornecedor,
                            telefone_fornecedor = EXCLUDED.telefone_fornecedor,
                            conferente = EXCLUDED.conferente,
                            pagamento_a_vista = EXCLUDED.pagamento_a_vista,
                            data_pagamento = EXCLUDED.data_pagamento,
                            caminho_foto = EXCLUDED.caminho_foto,
                            assinatura_conferente = EXCLUDED.assinatura_conferente,
                            assinatura_entregador = EXCLUDED.assinatura_entregador,
                            status_nota = EXCLUDED.status_nota,
                            tipo_operacao = EXCLUDED.tipo_operacao,
                            observacoes = EXCLUDED.observacoes,
                            foto_b64 = COALESCE(NULLIF(EXCLUDED.foto_b64, ''), romaneios.foto_b64),
                            ass_conf_b64 = COALESCE(NULLIF(EXCLUDED.ass_conf_b64, ''), romaneios.ass_conf_b64),
                            ass_ent_b64 = COALESCE(NULLIF(EXCLUDED.ass_ent_b64, ''), romaneios.ass_ent_b64)
                        RETURNING id
                        """,
                        vals,
                    )
                    neon_rom_id = cur_neon.fetchone()[0]
                    cur_sup.execute(
                        "SELECT produto, quantidade, unidade, valor_unitario, valor_total FROM romaneio_itens WHERE romaneio_id = %s ORDER BY id ASC",
                        (sup_rom_id,),
                    )
                    itens_sup = cur_sup.fetchall()
                    cur_neon.execute("DELETE FROM romaneio_itens WHERE romaneio_id = %s", (neon_rom_id,))
                    for it in itens_sup:
                        cur_neon.execute(
                            "INSERT INTO romaneio_itens (romaneio_id, produto, quantidade, unidade, valor_unitario, valor_total) VALUES (%s, %s, %s, %s, %s, %s)",
                            (neon_rom_id, it[0], it[1], it[2], it[3], it[4]),
                        )

            elif tabela == "troca_avarias":
                cur_sup.execute("""
                    SELECT numero_controle, data_operacao, setor_loja, fornecedor, conferente,
                           observacoes, assinatura_responsavel_b64, assinatura_fornecedor_b64,
                           codigo_fornecedor, status
                    FROM troca_avarias WHERE numero_controle = %s
                """, (chave_unica,))
                row_troca = cur_sup.fetchone()
                if row_troca:
                    cur_neon.execute("""
                        INSERT INTO troca_avarias
                        (numero_controle, data_operacao, setor_loja, fornecedor, conferente, observacoes,
                         assinatura_responsavel_b64, assinatura_fornecedor_b64, codigo_fornecedor, status)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                        ON CONFLICT (numero_controle) DO UPDATE SET
                            data_operacao = EXCLUDED.data_operacao,
                            setor_loja = EXCLUDED.setor_loja,
                            fornecedor = EXCLUDED.fornecedor,
                            conferente = EXCLUDED.conferente,
                            observacoes = EXCLUDED.observacoes,
                            assinatura_responsavel_b64 = EXCLUDED.assinatura_responsavel_b64,
                            assinatura_fornecedor_b64 = EXCLUDED.assinatura_fornecedor_b64,
                            codigo_fornecedor = EXCLUDED.codigo_fornecedor,
                            status = EXCLUDED.status
                        RETURNING id
                    """, row_troca)
                    neon_troca_id = cur_neon.fetchone()[0]
                    cur_sup.execute("SELECT codigo_produto, descricao_produto, quantidade, unidade FROM troca_avarias_itens WHERE troca_id = (SELECT id FROM troca_avarias WHERE numero_controle = %s) ORDER BY id", (chave_unica,))
                    itens_troca_sup = cur_sup.fetchall()
                    cur_neon.execute("DELETE FROM troca_avarias_itens WHERE troca_id = %s", (neon_troca_id,))
                    for item_t in itens_troca_sup:
                        cur_neon.execute("""
                            INSERT INTO troca_avarias_itens (troca_id, codigo_produto, descricao_produto, quantidade, unidade)
                            VALUES (%s,%s,%s,%s,%s)
                        """, (neon_troca_id, item_t[0], item_t[1], item_t[2], item_t[3]))

            elif tabela == "bonificacoes":
                partes = chave_unica.split("||", 2)
                if len(partes) == 3:
                    n_nota, n_loja, n_dt = partes
                    cur_sup.execute(
                        """
                        SELECT numero_nota, loja, data_entrada, valor_bonificacao, status,
                               produto_hortifruti, caminho_anexo, tipo_bonificacao, anexo_b64
                        FROM bonificacoes
                        WHERE numero_nota = %s AND loja = %s AND data_entrada = %s
                        ORDER BY id DESC LIMIT 1
                        """,
                        (n_nota, n_loja, n_dt),
                    )
                    row = cur_sup.fetchone()
                    if row:
                        cur_neon.execute(
                            "SELECT id FROM bonificacoes WHERE numero_nota = %s AND loja = %s AND data_entrada = %s LIMIT 1",
                            (n_nota, n_loja, n_dt),
                        )
                        ex = cur_neon.fetchone()
                        if ex:
                            cur_neon.execute(
                                """
                                UPDATE bonificacoes SET
                                    valor_bonificacao = %s, status = %s, produto_hortifruti = %s,
                                    caminho_anexo = %s, tipo_bonificacao = %s,
                                    anexo_b64 = COALESCE(NULLIF(%s, ''), anexo_b64)
                                WHERE id = %s
                                """,
                                (row[3], row[4], row[5], row[6], row[7], row[8], ex[0]),
                            )
                        else:
                            cur_neon.execute(
                                """
                                INSERT INTO bonificacoes (
                                    numero_nota, loja, data_entrada, valor_bonificacao, status,
                                    produto_hortifruti, caminho_anexo, tipo_bonificacao, anexo_b64
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                                """,
                                row,
                            )

            elif tabela == "baixas_avarias":
                partes = chave_unica.split("||", 3)
                if len(partes) == 4:
                    b_loja, b_dt, b_ref, b_nf = partes
                    cur_sup.execute(
                        """
                        SELECT loja_baixa, data_baixa, ref_bon_transferen, nf_baixa, nf_b_entrada,
                               produto_hortifruti, quantidade_kg_cx, valor_total_avaria,
                               saldo_restante_nota, saldo_total_disponivel, nf_baixa_b64
                        FROM baixas_avarias
                        WHERE loja_baixa = %s AND data_baixa = %s AND ref_bon_transferen = %s AND nf_b_entrada = %s
                        ORDER BY id DESC LIMIT 1
                        """,
                        (b_loja, b_dt, b_ref, b_nf),
                    )
                    row = cur_sup.fetchone()
                    if row:
                        cur_neon.execute(
                            """
                            SELECT id FROM baixas_avarias
                            WHERE loja_baixa = %s AND data_baixa = %s AND ref_bon_transferen = %s AND nf_b_entrada = %s
                            LIMIT 1
                            """,
                            (b_loja, b_dt, b_ref, b_nf),
                        )
                        ex = cur_neon.fetchone()
                        if ex:
                            cur_neon.execute(
                                """
                                UPDATE baixas_avarias SET
                                    nf_baixa = %s, produto_hortifruti = %s, quantidade_kg_cx = %s,
                                    valor_total_avaria = %s, saldo_restante_nota = %s,
                                    saldo_total_disponivel = %s,
                                    nf_baixa_b64 = COALESCE(NULLIF(%s, ''), nf_baixa_b64)
                                WHERE id = %s
                                """,
                                (row[3], row[5], row[6], row[7], row[8], row[9], row[10], ex[0]),
                            )
                        else:
                            cur_neon.execute(
                                """
                                INSERT INTO baixas_avarias (
                                    loja_baixa, data_baixa, ref_bon_transferen, nf_baixa, nf_b_entrada,
                                    produto_hortifruti, quantidade_kg_cx, valor_total_avaria,
                                    saldo_restante_nota, saldo_total_disponivel, nf_baixa_b64
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                                """,
                                row,
                            )

            sincronizados_ids.append(log_id)
        except Exception:
            conn_neon.rollback()
            raise

    conn_neon.commit()
    st.cache_data.clear()
    for lid in sincronizados_ids:
        cur_sup.execute(
            "UPDATE _contingencia_sync_log SET sincronizado = 1, sincronizado_em = CURRENT_TIMESTAMP WHERE id = %s",
            (lid,),
        )
    conn_supabase.commit()
    st.cache_data.clear()
    return len(sincronizados_ids)


def _espelhar_base_para_reserva(conn_neon, conn_supabase):
    """Mantém o banco reserva (Supabase) aquecido e espelhado com os dados mestres e recentes do Neon."""
    _garantir_schema_postgres(conn_supabase)
    cur_n = conn_neon.cursor()
    cur_s = conn_supabase.cursor()

    cur_n.execute("SELECT nome, login, senha, perfil, tema_bg, notif_desktop, custom_bg_b64 FROM usuarios")
    for r in cur_n.fetchall():
        cur_s.execute(
            """
            INSERT INTO usuarios (nome, login, senha, perfil, tema_bg, notif_desktop, custom_bg_b64)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (login) DO UPDATE SET
                nome = EXCLUDED.nome, senha = EXCLUDED.senha, perfil = EXCLUDED.perfil,
                tema_bg = EXCLUDED.tema_bg, notif_desktop = EXCLUDED.notif_desktop, custom_bg_b64 = EXCLUDED.custom_bg_b64
            """,
            r,
        )

    cur_n.execute("SELECT codigo_barras, codigo_produto, nome, unidade_padrao FROM produtos")
    for r in cur_n.fetchall():
        cur_s.execute(
            """
            INSERT INTO produtos (codigo_barras, codigo_produto, nome, unidade_padrao)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (nome) DO UPDATE SET
                codigo_barras = EXCLUDED.codigo_barras,
                codigo_produto = EXCLUDED.codigo_produto,
                unidade_padrao = EXCLUDED.unidade_padrao
            """,
            r,
        )

    cur_n.execute("SELECT codigo_fornecedor, cnpj, nome FROM fornecedores")
    for r in cur_n.fetchall():
        cur_s.execute(
            """
            INSERT INTO fornecedores (codigo_fornecedor, cnpj, nome)
            VALUES (%s, %s, %s)
            ON CONFLICT (nome) DO UPDATE SET
                codigo_fornecedor = EXCLUDED.codigo_fornecedor,
                cnpj = EXCLUDED.cnpj
            """,
            r,
        )

    cur_n.execute(
        """
        SELECT numero_nota, loja, data_entrada, valor_bonificacao, status,
               produto_hortifruti, caminho_anexo, tipo_bonificacao, anexo_b64
        FROM bonificacoes ORDER BY id DESC LIMIT 300
        """
    )
    for r in cur_n.fetchall():
        cur_s.execute(
            "SELECT id FROM bonificacoes WHERE numero_nota = %s AND loja = %s AND data_entrada = %s LIMIT 1",
            (r[0], r[1], r[2]),
        )
        ex = cur_s.fetchone()
        if ex:
            cur_s.execute(
                "UPDATE bonificacoes SET valor_bonificacao = %s, status = %s, produto_hortifruti = %s, tipo_bonificacao = %s WHERE id = %s",
                (r[3], r[4], r[5], r[7], ex[0]),
            )
        else:
            cur_s.execute(
                """
                INSERT INTO bonificacoes (
                    numero_nota, loja, data_entrada, valor_bonificacao, status,
                    produto_hortifruti, caminho_anexo, tipo_bonificacao, anexo_b64
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                r,
            )

    conn_supabase.commit()


class _CursorContingenciaWrapper:
    def __init__(self, real_cursor, conn_reserva, em_contingencia):
        self._cur = real_cursor
        self._conn_reserva = conn_reserva
        self._em_contingencia = em_contingencia
        self._ultimo_romaneio_num = None

    def _rastrear_escrita(self, sql, params):
        if not self._em_contingencia or not sql:
            return
        sql_clean = " ".join(str(sql).strip().split())
        sql_up = sql_clean.upper()
        if not (sql_up.startswith("INSERT INTO") or sql_up.startswith("UPDATE ")):
            return
        p = tuple(params) if params is not None else ()
        try:
            if "INTO ROMANEIOS " in sql_up and len(p) >= 1:
                self._ultimo_romaneio_num = str(p[0])
                _registrar_pendencia_contingencia(self._conn_reserva, "romaneios", str(p[0]))
            elif "INTO ROMANEIO_ITENS " in sql_up and self._ultimo_romaneio_num:
                _registrar_pendencia_contingencia(self._conn_reserva, "romaneios", self._ultimo_romaneio_num)
            elif "UPDATE ROMANEIOS " in sql_up and len(p) >= 1:
                rid = p[-1]
                c_tmp = self._conn_reserva.cursor()
                c_tmp.execute("SELECT numero_romaneio FROM romaneios WHERE id = %s", (rid,))
                r_num = c_tmp.fetchone()
                if r_num:
                    _registrar_pendencia_contingencia(self._conn_reserva, "romaneios", str(r_num[0]))
            elif "INTO TROCA_AVARIAS " in sql_up and len(p) >= 1:
                _registrar_pendencia_contingencia(self._conn_reserva, "troca_avarias", str(p[0]))
            elif "INTO TROCA_AVARIAS_ITENS " in sql_up and len(p) >= 1:
                c_tmp = self._conn_reserva.cursor()
                c_tmp.execute("SELECT numero_controle FROM troca_avarias WHERE id = %s", (p[0],))
                r_troca = c_tmp.fetchone()
                if r_troca:
                    _registrar_pendencia_contingencia(self._conn_reserva, "troca_avarias", str(r_troca[0]))
            elif "INTO BONIFICACOES " in sql_up and len(p) >= 3:
                chave = f"{p[0]}||{p[1]}||{p[2]}"
                _registrar_pendencia_contingencia(self._conn_reserva, "bonificacoes", chave)
            elif "UPDATE BONIFICACOES " in sql_up:
                c_tmp = self._conn_reserva.cursor()
                if "WHERE ID = %S" in sql_up and len(p) >= 1:
                    c_tmp.execute("SELECT numero_nota, loja, data_entrada FROM bonificacoes WHERE id = %s", (p[-1],))
                    rb = c_tmp.fetchone()
                    if rb:
                        _registrar_pendencia_contingencia(self._conn_reserva, "bonificacoes", f"{rb[0]}||{rb[1]}||{rb[2]}")
                elif "TRIM(NUMERO_NOTA)" in sql_up and len(p) >= 1:
                    c_tmp.execute("SELECT numero_nota, loja, data_entrada FROM bonificacoes WHERE TRIM(numero_nota) = TRIM(%s)", (p[-1],))
                    for rb in c_tmp.fetchall():
                        _registrar_pendencia_contingencia(self._conn_reserva, "bonificacoes", f"{rb[0]}||{rb[1]}||{rb[2]}")
            elif "INTO BAIXAS_AVARIAS " in sql_up and len(p) >= 5:
                chave = f"{p[0]}||{p[1]}||{p[2]}||{p[4]}"
                _registrar_pendencia_contingencia(self._conn_reserva, "baixas_avarias", chave)
            elif "UPDATE BAIXAS_AVARIAS " in sql_up and len(p) >= 1:
                c_tmp = self._conn_reserva.cursor()
                c_tmp.execute("SELECT loja_baixa, data_baixa, ref_bon_transferen, nf_b_entrada FROM baixas_avarias WHERE id = %s", (p[-1],))
                rbx = c_tmp.fetchone()
                if rbx:
                    _registrar_pendencia_contingencia(self._conn_reserva, "baixas_avarias", f"{rbx[0]}||{rbx[1]}||{rbx[2]}||{rbx[3]}")
            elif "INTO PRODUTOS " in sql_up and len(p) >= 3:
                _registrar_pendencia_contingencia(self._conn_reserva, "produtos", str(p[2]))
            elif "UPDATE PRODUTOS " in sql_up and len(p) >= 3:
                _registrar_pendencia_contingencia(self._conn_reserva, "produtos", str(p[2]))
            elif "INTO FORNECEDORES " in sql_up and len(p) >= 3:
                _registrar_pendencia_contingencia(self._conn_reserva, "fornecedores", str(p[2]))
            elif "UPDATE FORNECEDORES " in sql_up and len(p) >= 3:
                _registrar_pendencia_contingencia(self._conn_reserva, "fornecedores", str(p[2]))
            elif "INTO USUARIOS " in sql_up and len(p) >= 2:
                _registrar_pendencia_contingencia(self._conn_reserva, "usuarios", str(p[1]))
            elif "UPDATE USUARIOS " in sql_up and len(p) >= 2:
                c_tmp = self._conn_reserva.cursor()
                c_tmp.execute("SELECT login FROM usuarios WHERE id = %s", (p[-1],))
                ru = c_tmp.fetchone()
                if ru:
                    _registrar_pendencia_contingencia(self._conn_reserva, "usuarios", str(ru[0]))
            elif "INTO WALLPAPERS " in sql_up and len(p) >= 1:
                _registrar_pendencia_contingencia(self._conn_reserva, "wallpapers", str(p[0]))
        except Exception:
            pass

    def execute(self, sql, params=None):
        res = self._cur.execute(sql, params) if params is not None else self._cur.execute(sql)
        self._rastrear_escrita(sql, params)
        return res

    def executemany(self, sql, seq_of_params):
        res = self._cur.executemany(sql, seq_of_params)
        for p in seq_of_params:
            self._rastrear_escrita(sql, p)
        return res

    def __getattr__(self, name):
        return getattr(self._cur, name)


class _ConnContingenciaWrapper:
    def __init__(self, real_conn, em_contingencia=False):
        self._conn = real_conn
        self._em_contingencia = em_contingencia

    def cursor(self, *args, **kwargs):
        return _CursorContingenciaWrapper(self._conn.cursor(*args, **kwargs), self._conn, self._em_contingencia)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def tentar_reconciliacao_automatica(forcar=False):
    neon_url, supabase_url = _obter_urls_postgres()
    if not neon_url or not supabase_url:
        return 0
    agora = time_module.time()
    ultimo_check = st.session_state.get("_ultimo_sync_contingencia_ts", 0.0)
    if not forcar and (agora - ultimo_check) < 20:
        return 0
    st.session_state["_ultimo_sync_contingencia_ts"] = agora

    conn_n = None
    conn_s = None
    try:
        conn_n = _conectar_pg_direto(neon_url, timeout=12, tentativas=1)
        conn_s = _conectar_pg_direto(supabase_url, timeout=12, tentativas=1)
        qtd_sync = _sincronizar_reserva_para_principal(conn_n, conn_s)
        if qtd_sync > 0:
            st.session_state["_qtd_ultima_sincronizacao"] = qtd_sync
            st.session_state["_banco_ativo_modo"] = "Neon (Principal)"
        return qtd_sync
    except Exception:
        return 0
    finally:
        if conn_n:
            try:
                conn_n.close()
            except Exception:
                pass
        if conn_s:
            try:
                conn_s.close()
            except Exception:
                pass


def get_db_connection(ping_only=False):
    neon_url, supabase_url = _obter_urls_postgres()
    if neon_url:
        erro_neon = None
        try:
            # Disjuntor: se o Neon falhou há pouco, vai direto para a reserva (não trava a tela esperando de novo).
            if supabase_url and time_module.time() < _CB["neon_ate"]:
                raise RuntimeError("Neon em pausa temporária após falha recente; usando reserva.")
            conn_neon = _conectar_pg_direto(neon_url, timeout=12, tentativas=1)
            _CB["neon_ate"] = 0.0
            _CB["sup_pronto_ate"] = 0.0
            st.session_state["_banco_ativo_modo"] = "Neon (Principal)"
            if not ping_only and supabase_url:
                _agora_sync = time_module.time()
                if _agora_sync - st.session_state.get("_ultimo_check_sync_conn", 0.0) >= 60:
                    st.session_state["_ultimo_check_sync_conn"] = _agora_sync
                    try:
                        conn_sup_tmp = _conectar_pg_direto(supabase_url, timeout=8, tentativas=1)
                        try:
                            qtd_sinc = _sincronizar_reserva_para_principal(conn_neon, conn_sup_tmp)
                            if qtd_sinc > 0:
                                st.session_state["_qtd_ultima_sincronizacao"] = qtd_sinc
                        finally:
                            conn_sup_tmp.close()
                    except Exception:
                        pass
            return _ConnContingenciaWrapper(conn_neon, em_contingencia=False), "postgres"
        except Exception as e_neon:
            erro_neon = e_neon
            if supabase_url and "pausa temporária" not in str(e_neon):
                _CB["neon_ate"] = time_module.time() + 30

        if supabase_url:
            try:
                conn_sup = _conectar_pg_direto(supabase_url, timeout=12, tentativas=2)
                # Schema e limpeza de cache só uma vez a cada 10 min (antes rodava em TODA conexão).
                if time_module.time() >= _CB["sup_pronto_ate"]:
                    _garantir_schema_postgres(conn_sup)
                    _garantir_tabelas_controle_contingencia(conn_sup)
                    conn_sup.commit()
                    st.cache_data.clear()
                    _CB["sup_pronto_ate"] = time_module.time() + 600
                st.session_state["_banco_ativo_modo"] = "Supabase (Contingência Ativa)"
                if not ping_only:
                    st.warning("⚠️ Neon indisponível no momento. Modo contingência ativado no Supabase — tudo que for salvo será sincronizado automaticamente para o Neon assim que ele voltar.")
                return _ConnContingenciaWrapper(conn_sup, em_contingencia=True), "postgres"
            except Exception as e_sup:
                if not ping_only:
                    st.error(f"Erro crítico: Neon ({erro_neon}) e Supabase reserva ({e_sup}) indisponíveis.")
                raise e_sup

        if not ping_only:
            st.error(f"Erro crítico ao conectar no PostgreSQL (Neon): {erro_neon}")
        raise erro_neon

    conn = sqlite3.connect("romaneio_hortifruti.db", timeout=10)
    return conn, "sqlite"


def executar_keep_alive_banco():
    neon_url, supabase_url = _obter_urls_postgres()
    status_detalhes = []
    if neon_url:
        conn_n = None
        conn_s = None
        try:
            conn_n = _conectar_pg_direto(neon_url, timeout=15, tentativas=2)
            cur_n = conn_n.cursor()
            cur_n.execute("SELECT 1")
            cur_n.fetchone()
            conn_n.commit()
            status_detalhes.append("neon:ok")
        except Exception as e_n:
            status_detalhes.append(f"neon:err({e_n})")

        if supabase_url:
            try:
                conn_s = _conectar_pg_direto(supabase_url, timeout=15, tentativas=2)
                cur_s = conn_s.cursor()
                cur_s.execute("SELECT 1")
                cur_s.fetchone()
                conn_s.commit()
                status_detalhes.append("supabase:ok")
                if conn_n is not None:
                    sinc = _sincronizar_reserva_para_principal(conn_n, conn_s)
                    if sinc > 0:
                        status_detalhes.append(f"sync:{sinc}")
                    _espelhar_base_para_reserva(conn_n, conn_s)
                    status_detalhes.append("mirror:ok")
            except Exception as e_s:
                status_detalhes.append(f"supabase:err({e_s})")
            finally:
                if conn_s:
                    try:
                        conn_s.close()
                    except Exception:
                        pass
        if conn_n:
            try:
                conn_n.close()
            except Exception:
                pass
        return True, " | ".join(status_detalhes)

    conn, db_type = get_db_connection(ping_only=True)
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        return True, db_type
    finally:
        conn.close()


def gerar_identificador_numerico_curto(tabela):
    """Gera um identificador numérico de seis dígitos que ainda não está em uso."""
    colunas = {"romaneios": "numero_romaneio", "troca_avarias": "numero_controle"}
    coluna = colunas.get(tabela)
    if not coluna:
        raise ValueError("Tabela de identificador inválida.")
    conn, db_type = get_db_connection()
    try:
        cur = conn.cursor()
        placeholder = "%s" if db_type == "postgres" else "?"
        for _ in range(100):
            numero = f"{uuid.uuid4().int % 1_000_000:06d}"
            cur.execute(f"SELECT 1 FROM {tabela} WHERE {coluna} = {placeholder} LIMIT 1", (numero,))
            if not cur.fetchone():
                return numero
        raise RuntimeError("Não foi possível gerar um número livre de seis dígitos.")
    finally:
        conn.close()


# Expediente: seg-sex, das 06:00 às 18:00 (Manaus). Nesse período o próprio uso mantém o banco acordado,
# então o ping só atua FORA do expediente (noites e fins de semana).
HORA_INICIO_EXPEDIENTE = 6
HORA_FIM_EXPEDIENTE = 18

def _em_horario_de_expediente():
    agora_mn = datetime.now(ZoneInfo("America/Manaus"))
    return agora_mn.weekday() < 5 and HORA_INICIO_EXPEDIENTE <= agora_mn.hour < HORA_FIM_EXPEDIENTE

if st.query_params.get("ping") == "1":
    if st.query_params.get("forcar") != "1" and _em_horario_de_expediente():
        st.write("OK - em horário de expediente (seg-sex 06:00-18:00, Manaus). Ping não necessário, o uso mantém o banco ativo.")
        st.stop()
    try:
        _, _db_t = executar_keep_alive_banco()
        st.write(f"OK - keep-alive & sync ativo ({_db_t})")
        st.stop()
    except Exception as _err_ping:
        st.write(f"PING_ERR: {_err_ping}")
        st.stop()


def parse_float_ptbr(valor_str):
    if not valor_str or not str(valor_str).strip():
        return 0.0
    try:
        limpo = str(valor_str).replace("R$", "").strip()
        if "." in limpo and "," in limpo:
            limpo = limpo.replace(".", "").replace(",", ".")
        elif "," in limpo:
            limpo = limpo.replace(",", ".")
        return float(limpo)
    except Exception:
        return 0.0

def _flash_guardar(chave, nivel, texto):
    """Guarda uma mensagem para ser exibida depois do st.rerun() (que apaga o que foi mostrado antes)."""
    st.session_state[f"_flash_{chave}"] = (nivel, texto)

def _flash_mostrar(chave):
    item = st.session_state.pop(f"_flash_{chave}", None)
    if item:
        nivel, texto = item
        getattr(st, nivel, st.info)(texto)

def _limpar_chaves_formulario(prefixos, sufixo_antigo):
    """Remove do session_state os campos do formulário antigo (prefixo_..._<sufixo>[_...])."""
    import re as _re_lf
    padrao = _re_lf.compile(r"^(" + "|".join(_re_lf.escape(p) for p in prefixos) + r").*_" + str(sufixo_antigo) + r"(_|$)")
    for k in list(st.session_state.keys()):
        if padrao.match(str(k)):
            st.session_state.pop(k, None)

def _mostrar_tabela_paginada(df, chave, rotulo):
    tamanho_key = f"{chave}_tamanho"
    pagina_key = f"{chave}_pagina"
    tamanho = st.selectbox(
        "Linhas por página",
        options=[25, 50, 100],
        index=0,
        key=tamanho_key,
    )
    total = len(df)
    pagina, total_paginas, inicio, tamanho = pagination_bounds(
        st.session_state.get(pagina_key, 1),
        tamanho,
        total,
    )
    st.session_state[pagina_key] = pagina

    col_anterior, col_info, col_proxima = st.columns([1, 3, 1])
    if col_anterior.button("← Anterior", key=f"{chave}_anterior", disabled=pagina <= 1):
        st.session_state[pagina_key] = pagina - 1
        st.rerun()
    col_info.markdown(f"**{rotulo}: página {pagina}/{total_paginas} — {total} registros**")
    if col_proxima.button("Próxima →", key=f"{chave}_proxima", disabled=pagina >= total_paginas):
        st.session_state[pagina_key] = pagina + 1
        st.rerun()

    st.dataframe(df.iloc[inicio:inicio + tamanho], use_container_width=True, hide_index=True)

def _controles_paginacao_bi(chave, total, filtros):
    pagina_key = f"{chave}_pagina"
    filtro_key = f"{chave}_filtros_pagina"
    filtros_serializados = json.dumps([str(valor) for valor in filtros], ensure_ascii=False)
    if st.session_state.get(filtro_key) != filtros_serializados:
        st.session_state[filtro_key] = filtros_serializados
        st.session_state[pagina_key] = 1

    tamanho_key = f"{chave}_tamanho"
    tamanho = st.selectbox("Linhas por página", [25, 50, 100], key=tamanho_key)
    pagina, total_paginas, inicio, limite = pagination_bounds(
        st.session_state.get(pagina_key, 1),
        tamanho,
        total,
    )
    st.session_state[pagina_key] = pagina

    col_anterior, col_info, col_proxima = st.columns([1, 3, 1])
    if col_anterior.button("← Anterior", key=f"{chave}_anterior", disabled=pagina <= 1):
        st.session_state[pagina_key] = pagina - 1
        st.rerun()
    col_info.markdown(f"**Página {pagina}/{total_paginas} — {total} registros**")
    if col_proxima.button("Próxima →", key=f"{chave}_proxima", disabled=pagina >= total_paginas):
        st.session_state[pagina_key] = pagina + 1
        st.rerun()
    return limite, inicio

def _consultar_consolidacao_recebimento_bi(filtros, limite, offset, contar=False):
    conn, db_type = get_db_connection()
    try:
        count_query, count_params, page_query, page_params = build_receipt_summary_queries(
            db_type,
            filtros,
            limite,
            offset,
        )
        inicio = time_module.perf_counter()
        total = None
        if contar:
            cursor = conn.cursor()
            cursor.execute(count_query, count_params)
            total = int(cursor.fetchone()[0])
            resultado = pd.DataFrame()
        else:
            resultado = pd.read_sql_query(page_query, conn, params=page_params)
        duracao_ms = (time_module.perf_counter() - inicio) * 1000
        total_log = total if total is not None else "contagem omitida"
        print(f"[PERF] BI consolidação paginada: {duracao_ms:.0f} ms; {len(resultado)}/{total_log} linhas")
        return resultado, total
    finally:
        conn.close()

def _bi_grafico_solicitado(chave, filtros):
    estado_key = f"{chave}_filtros_gerados"
    filtros_atuais = json.dumps([str(valor) for valor in filtros], ensure_ascii=False)
    if st.button("📊 Gerar/atualizar gráfico", key=f"{chave}_gerar"):
        st.session_state[estado_key] = filtros_atuais
    if st.session_state.get(estado_key) == filtros_atuais:
        return True
    st.info("Selecione os filtros desejados e clique em **Gerar/atualizar gráfico** para criar a análise.")
    return False

@st.cache_data(ttl=300, max_entries=8, show_spinner=False)
def _bi_csv_cached(dataframe):
    return dataframe.to_csv(index=False, sep=";").encode("utf-8-sig")

def _r2(valor):
    """Arredonda em centavos, evitando resíduos de ponto flutuante (ex.: 4207.159999999)."""
    try:
        return round(float(valor or 0.0) + 1e-9, 2)
    except Exception:
        return 0.0

def saldo_real_nf_no_banco(conn, db_type, nf):
    """Lê do banco, no momento da chamada, a situação real de uma NF de B. ENTRADA:
    (valor original somado de todas as linhas, total das baixas, saldo, nota_cadastrada)."""
    nf = str(nf or "").strip()
    if not nf:
        return 0.0, 0.0, 0.0, False
    ph = "%s" if db_type == "postgres" else "?"
    cur = conn.cursor()
    cur.execute(
        f"SELECT COALESCE(SUM(valor_bonificacao), 0), COUNT(*) FROM bonificacoes "
        f"WHERE TRIM(numero_nota) = TRIM({ph}) AND LOWER(COALESCE(tipo_bonificacao, '')) NOT LIKE {ph}",
        (nf, "%transfer%"),
    )
    r_o = cur.fetchone()
    cur.execute(
        f"SELECT COALESCE(SUM(valor_total_avaria), 0) FROM baixas_avarias WHERE TRIM(nf_b_entrada) = TRIM({ph})",
        (nf,),
    )
    r_u = cur.fetchone()
    orig = _r2(r_o[0]); usado = _r2(r_u[0])
    return orig, usado, _r2(max(0.0, orig - usado)), bool(r_o[1])

def status_nota_entrada(orig, usado, cadastrada=True):
    if not cadastrada:
        return "NF de entrada não encontrada no cadastro"
    if _r2(orig - usado) <= 0:
        return "Totalmente Utilizada"
    if usado > 0:
        return "Parcialmente Utilizada"
    return "Disponível"

_EMOJIS_HORTIFRUTI = [
    (r"\bBATATA\s+DOCE", "🍠"), (r"\bBATATA", "🥔"),
    (r"\bABACAXI", "🍍"), (r"\bBANANA", "🍌"), (r"\bMACAS?\b|\bMACA\s+(?!XEIRA)", "🍎"),
    (r"\bLARANJA", "🍊"), (r"\bTANGERINA|\bPONKAN|\bMEXERICA", "🍊"), (r"\bLIMAO|\bLIMA\b", "🍋"),
    (r"\bMELANCIA", "🍉"), (r"\bMELAO", "🍈"), (r"\bUVA", "🍇"), (r"\bMORANGO", "🍓"),
    (r"\bPERA\b|\bPERAS\b", "🍐"), (r"\bPESSEGO|\bNECTARINA", "🍑"), (r"\bCEREJA", "🍒"),
    (r"\bKIWI", "🥝"), (r"\bCOCO", "🥥"), (r"\bABACATE", "🥑"), (r"\bMANGA\b", "🥭"),
    (r"\bTOMATE", "🍅"), (r"\bCENOURA", "🥕"), (r"\bCEBOLA", "🧅"), (r"\bALHO\b", "🧄"),
    (r"\bPIMENTAO", "🫑"), (r"\bPIMENTA", "🌶️"), (r"\bPEPINO", "🥒"), (r"\bBROCOLIS|\bBROCOLI", "🥦"),
    (r"\bALFACE|\bCOUVE|\bREPOLHO|\bRUCULA|\bAGRIAO", "🥬"), (r"\bMILHO", "🌽"),
    (r"\bBERINJELA", "🍆"), (r"\bCOGUMELO|\bCHAMPIGNON", "🍄"), (r"\bABOBORA", "🎃"),
    (r"\bAMENDOIM", "🥜"),
]

def rotulo_produto_chat(nome):
    """Coloca o emoji do hortifrúti na frente do nome, se existir um. Sem emoji, devolve o nome como veio."""
    nome = str(nome or "").strip()
    if not nome:
        return nome
    try:
        import unicodedata, re as _re
        norm = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode("ascii").upper()
        for padrao, emoji in _EMOJIS_HORTIFRUTI:
            if _re.search(padrao, norm):
                return f"{emoji} {nome}"
    except Exception:
        pass
    return nome

def emoji_status_nota(status):
    st_norm = str(status or "").strip().lower()
    if st_norm.startswith("totalmente"):
        return "🔴"
    if st_norm.startswith("parcialmente"):
        return "🟡"
    if st_norm.startswith("dispon"):
        return "🟢"
    return "⚪"

def bloco_saldo_chat(titulo_saldo, orig, usado, cadastrada=True):
    """Semáforo do saldo: 🟢 saldo = valor original | 🟡 parcialmente utilizada | 🔴 saldo zerado (+ ✅ tratativa finalizada)."""
    orig = _r2(orig); usado = _r2(usado)
    saldo = _r2(max(0.0, orig - usado))
    if not cadastrada:
        return f"⚪ Status da nota de entrada: NF de entrada não encontrada no cadastro"
    if saldo <= 0:
        emoji, status = "🔴", "Totalmente Utilizada"
    elif usado <= 0:
        emoji, status = "🟢", "Disponível"
    else:
        emoji, status = "🟡", "Parcialmente Utilizada"
    txt = (
        f"{emoji} {titulo_saldo}: R$ {fmt_ptbr(saldo, 2)} (de R$ {fmt_ptbr(orig, 2)})\n"
        f"{emoji} Status da nota de entrada: {status}"
    )
    if status == "Totalmente Utilizada":
        txt += "\n✅ Tratativa finalizada — saldo zerado"
    return txt

def emitir_notificacao_desktop_web(titulo, mensagem):
    js_code = f"""
    <script>
    if ("Notification" in window) {{
        if (Notification.permission === "granted") {{
            new Notification("{titulo}", {{ body: "{mensagem}", icon: "https://cdn-icons-png.flaticon.com/512/3602/3602145.png" }});
        }} else if (Notification.permission !== "denied") {{
            Notification.requestPermission().then(function (permission) {{
                if (permission === "granted") {{
                    new Notification("{titulo}", {{ body: "{mensagem}" }});
                }}
            }});
        }}
    }}
    </script>
    """
    components.html(js_code, height=0)

def instalar_navegacao_enter_campos():
    components.html("""
    <script>
    const appDocument = window.parent.document;
    const listenerKey = "__horticontrolEnterNavegacaoInstalada";
    if (!appDocument[listenerKey]) {
        appDocument[listenerKey] = true;
        appDocument.addEventListener("keydown", (event) => {
            if (event.key !== "Enter" || event.shiftKey || event.isComposing) return;
            const target = event.target;
            const form = target.closest?.('[data-testid="stForm"]');
            const scope = form || appDocument.querySelector('[data-testid="stApp"]') || appDocument.body;

            if (form) {
                const botoesPesquisa = Array.from(
                    form.querySelectorAll('button[data-testid="stFormSubmitButton"]')
                );
                if (botoesPesquisa.some((botao) => botao.innerText.includes("Pesquisar"))) return;
            }
            if (target.closest?.('[data-testid="stMultiSelect"], textarea')) return;
            if (target.getAttribute?.("aria-expanded") === "true") return;

            const campos = Array.from(scope.querySelectorAll(
                'input:not([type="hidden"]):not([type="file"]):not([type="checkbox"]):not([type="radio"]), [role="combobox"], [data-testid="stFileUploader"] button'
            )).filter((campo) => {
                const tipo = campo.getAttribute("type");
                return campo.getClientRects().length > 0
                    && !campo.disabled
                    && !campo.readOnly
                    && tipo !== "submit"
                    && campo.getAttribute("aria-disabled") !== "true"
                    && !(campo.matches("input") && campo.closest('[role="combobox"]'))
            });
            const indiceAtual = campos.indexOf(target);
            if (indiceAtual < 0) return;

            event.preventDefault();
            const camposSeguintes = campos.slice(indiceAtual + 1);
            const proximoCampo = form
                ? camposSeguintes.find((campo) => campo.closest('[data-testid="stForm"]') === form)
                : camposSeguintes[0];
            if (proximoCampo) proximoCampo.focus();
        }, true);
    }
    </script>
    """, height=0)

def obter_token_google_drive_picker():
    """Atualiza no servidor o token OAuth já autorizado para o Google Drive Picker."""
    try:
        cfg = st.secrets.get("google_drive", {})
    except Exception:
        cfg = {}
    client_id = str(cfg.get("client_id", "")).strip()
    client_secret = str(cfg.get("client_secret", "")).strip()
    refresh_token = str(cfg.get("refresh_token", "")).strip()
    if not all((client_id, client_secret, refresh_token)):
        return None, "Configure client_id, client_secret e refresh_token em [google_drive] nos Secrets."
    try:
        from google.auth.transport.requests import Request as GoogleAuthRequest
        from google.oauth2.credentials import Credentials
        credenciais = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
            scopes=["https://www.googleapis.com/auth/drive.file"],
        )
        credenciais.refresh(GoogleAuthRequest())
        return credenciais.token, None
    except Exception as exc:
        print(f"GOOGLE DRIVE PICKER: não foi possível renovar o token ({type(exc).__name__}).")
        return None, "Não foi possível renovar a autorização do Google Drive. Confira os Secrets e tente novamente."


def enviar_anexo_google_drive(nome_arquivo, dados_arquivo, tipo_mime=None):
    """Envia um anexo para a pasta privada do Drive configurada nos Secrets."""
    try:
        cfg = st.secrets.get("google_drive", {})
    except Exception:
        cfg = {}

    client_id = str(cfg.get("client_id", "")).strip()
    client_secret = str(cfg.get("client_secret", "")).strip()
    refresh_token = str(cfg.get("refresh_token", "")).strip()
    folder_id = str(cfg.get("folder_id", "")).strip()
    if not all((client_id, client_secret, refresh_token, folder_id)):
        print("GOOGLE DRIVE: integração não configurada; verifique a seção [google_drive] nos Secrets.")
        return None, "Integração com Google Drive não configurada."

    try:
        from google.auth.transport.requests import Request as GoogleAuthRequest
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaIoBaseUpload

        credenciais = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
            scopes=["https://www.googleapis.com/auth/drive.file"],
        )
        credenciais.refresh(GoogleAuthRequest())
        servico_drive = build("drive", "v3", credentials=credenciais, cache_discovery=False)
        nome_seguro = re.sub(r"[^A-Za-z0-9._-]+", "_", str(nome_arquivo or "anexo")).strip("._")[:180] or "anexo"
        arquivo_drive = servico_drive.files().create(
            body={"name": nome_seguro, "parents": [folder_id]},
            media_body=MediaIoBaseUpload(
                io.BytesIO(dados_arquivo),
                mimetype=tipo_mime or "application/octet-stream",
                resumable=False,
            ),
            fields="id,webViewLink",
        ).execute()
        link_drive = arquivo_drive.get("webViewLink") or f"https://drive.google.com/open?id={arquivo_drive['id']}"
        return link_drive, None
    except Exception as erro_drive:
        print(f"GOOGLE DRIVE ERRO: {type(erro_drive).__name__}: {str(erro_drive)[:500]}")
        return None, f"Falha ao enviar anexo ao Google Drive ({type(erro_drive).__name__})."


def enviar_notificacao_google_chat_webhook_teste(mensagem, thread_key=None):
    """Mantém as simulações no webhook do espaço de teste."""
    try:
        webhook_url = str(st.secrets["google_chat"]["webhook_url"]).strip()
        if not webhook_url.startswith("https://chat.googleapis.com/"):
            print("GOOGLE CHAT TESTE: endereço do webhook inválido.")
            return False
        if thread_key:
            thread_key_url = quote(str(thread_key).strip(), safe="")
            webhook_url += ("&" if "?" in webhook_url else "?") + "threadKey=" + thread_key_url + "&messageReplyOption=REPLY_MESSAGE_OR_FAIL"
        payload_chat = {"text": str(mensagem)}
        if thread_key:
            payload_chat["thread"] = {"threadKey": str(thread_key).strip()}
        requisicao = Request(
            webhook_url,
            data=json.dumps(payload_chat, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=UTF-8"},
            method="POST",
        )
        with urlopen(requisicao, timeout=10) as resposta:
            return 200 <= resposta.status < 300
    except Exception as erro:
        print(f"GOOGLE CHAT TESTE ERRO: {type(erro).__name__}: {erro}")
        return False


def enviar_notificacao_google_chat_oficial(mensagem, thread_key=None):
    """Envia uma mensagem pela API OAuth ao espaço oficial do HortiControl."""
    try:
        cfg = st.secrets.get("google_chat_api", {})
    except Exception:
        cfg = {}
    client_id = str(cfg.get("client_id", "")).strip()
    client_secret = str(cfg.get("client_secret", "")).strip()
    refresh_token = str(cfg.get("refresh_token", "")).strip()
    space_name = str(cfg.get("space_id", "spaces/AAQAjBnIvQE")).strip() or "spaces/AAQAjBnIvQE"
    if not all((client_id, client_secret, refresh_token)):
        print("GOOGLE CHAT API: credenciais ausentes em [google_chat_api].")
        return False
    if not re.fullmatch(r"spaces/[A-Za-z0-9_-]+", space_name):
        print("GOOGLE CHAT API: space_id inválido em [google_chat_api].")
        return False

    try:
        from google.auth.transport.requests import Request as GoogleAuthRequest
        from google.oauth2.credentials import Credentials

        credenciais = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
            scopes=["https://www.googleapis.com/auth/chat.messages.create"],
        )
        credenciais.refresh(GoogleAuthRequest())

        endpoint = f"https://chat.googleapis.com/v1/{space_name}/messages"
        if thread_key:
            endpoint += "?messageReplyOption=REPLY_MESSAGE_OR_FAIL"
        payload_chat = {"text": str(mensagem)}
        if thread_key:
            payload_chat["thread"] = {"threadKey": str(thread_key).strip()}
        requisicao = Request(
            endpoint,
            data=json.dumps(payload_chat, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {credenciais.token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            method="POST",
        )
        with urlopen(requisicao, timeout=30) as resposta:
            if 200 <= resposta.status < 300:
                print(f"GOOGLE CHAT API: mensagem enviada ao espaço oficial. HTTP {resposta.status}.")
                return True
            print(f"GOOGLE CHAT API: resposta HTTP {resposta.status}.")
            return False
    except HTTPError as erro:
        try:
            detalhe = erro.read().decode("utf-8", errors="replace")
        except Exception:
            detalhe = "Não foi possível ler o detalhe da resposta."
        print(f"GOOGLE CHAT API ERRO HTTP: código {erro.code}. Detalhe: {detalhe[:1000]}")
        return False
    except URLError as erro:
        print(f"GOOGLE CHAT API ERRO DE CONEXÃO: {erro.reason}")
        return False
    except TimeoutError:
        print("GOOGLE CHAT API: tempo limite de conexão excedido.")
        return False
    except Exception as erro:
        print(f"GOOGLE CHAT API ERRO INESPERADO: {type(erro).__name__}: {erro}")
        return False

def _descarregar_fila_chat(max_itens=2):
    """Tenta reenviar mensagens que ficaram pendentes por falha de internet/Chat."""
    agora = time_module.time()
    with _FILA_CHAT["lock"]:
        if not _FILA_CHAT["itens"] or (agora - _FILA_CHAT["ultima_falha"]) < 60:
            return
        pendentes = list(_FILA_CHAT["itens"][:max_itens])
    for item in pendentes:
        ok = False
        try:
            ok = enviar_notificacao_google_chat_webhook_teste(item["msg"], thread_key=item["thread"])
        except Exception:
            ok = False
        with _FILA_CHAT["lock"]:
            if ok and item in _FILA_CHAT["itens"]:
                _FILA_CHAT["itens"].remove(item)
            elif not ok:
                item["tentativas"] += 1
                _FILA_CHAT["ultima_falha"] = time_module.time()
                if item["tentativas"] >= 5 or (time_module.time() - item["ts"]) > 6 * 3600:
                    if item in _FILA_CHAT["itens"]:
                        _FILA_CHAT["itens"].remove(item)
                break


def enviar_notificacao_google_chat(mensagem, thread_key=None):
    """Mantém operações reais no webhook de teste até a migração ser solicitada.
    Se o envio falhar, a mensagem fica em fila e é reenviada automaticamente (em ordem) quando a conexão voltar."""
    _descarregar_fila_chat()
    agora = time_module.time()
    ok = False
    if (agora - _FILA_CHAT["ultima_falha"]) >= 20:   # falhou há instantes: não trava a tela tentando de novo
        try:
            ok = enviar_notificacao_google_chat_webhook_teste(mensagem, thread_key=thread_key)
        except Exception:
            ok = False
    if not ok:
        with _FILA_CHAT["lock"]:
            _FILA_CHAT["ultima_falha"] = time_module.time()
            _FILA_CHAT["itens"].append({"msg": mensagem, "thread": thread_key, "tentativas": 1, "ts": time_module.time()})
    return ok


def criar_espaco_google_chat_api(nome_espaco, request_id):
    """Cria um espaço nomeado usando credenciais OAuth do usuário em [google_chat_api]."""
    try:
        cfg = st.secrets.get("google_chat_api", {})
    except Exception:
        cfg = {}
    client_id = str(cfg.get("client_id", "")).strip()
    client_secret = str(cfg.get("client_secret", "")).strip()
    refresh_token = str(cfg.get("refresh_token", "")).strip()
    if not all((client_id, client_secret, refresh_token)):
        return None, "Configure client_id, client_secret e refresh_token em [google_chat_api] nos Secrets do Streamlit."
    try:
        from google.auth.transport.requests import Request as GoogleAuthRequest
        from google.oauth2.credentials import Credentials
        credenciais = Credentials(
            token=None,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
            scopes=[
                "https://www.googleapis.com/auth/chat.spaces.create",
                "https://www.googleapis.com/auth/chat.messages.create",
            ],
        )
        credenciais.refresh(GoogleAuthRequest())
        endpoint = "https://chat.googleapis.com/v1/spaces?requestId=" + quote(str(request_id), safe="")
        payload = json.dumps({"displayName": str(nome_espaco).strip(), "spaceType": "SPACE"}, ensure_ascii=False).encode("utf-8")
        requisicao = Request(
            endpoint,
            data=payload,
            headers={
                "Authorization": f"Bearer {credenciais.token}",
                "Content-Type": "application/json; charset=UTF-8",
            },
            method="POST",
        )
        with urlopen(requisicao, timeout=30) as resposta:
            espaco = json.loads(resposta.read().decode("utf-8"))
        if not espaco.get("name"):
            return None, "A API não retornou o identificador do espaço criado."
        return espaco, None
    except Exception as erro:
        print(f"GOOGLE CHAT API: falha ao criar espaço: {type(erro).__name__}: {erro}")
        return None, f"{type(erro).__name__}: {erro}"


def _thread_key_google_chat(tipo, referencia):
    tipo_key = re.sub(r"[^A-Za-z0-9_-]", "-", str(tipo or "evento")).strip("-").lower()[:24] or "evento"
    ref_key = re.sub(r"[^A-Za-z0-9_-]", "-", str(referencia or "sem-referencia")).strip("-")[:80] or "sem-referencia"
    return f"horticontrol-{tipo_key}-{ref_key}"


def _rotulo_nova_bonificacao(tipo):
    if "transferência" in str(tipo or "").strip().lower():
        return "NOVA TRANSFERÊNCIA DE BONIFICAÇÃO CADASTRADA"
    return "NOVA BONIFICAÇÃO CADASTRADA"


def _enviar_fluxo_teste_chat(tipo, referencia, mensagens, destino="teste"):
    thread_key = _thread_key_google_chat(tipo, referencia)
    enviar_teste = enviar_notificacao_google_chat_oficial if destino == "oficial" else enviar_notificacao_google_chat_webhook_teste
    for indice, mensagem in enumerate(mensagens, start=1):
        # Mantém intervalo entre envios para não exceder a cota de mensagens.
        time_module.sleep(1.1)
        mensagem_teste = f"🧪 *TESTE DO HORTICONTROL — NÃO É UM REGISTRO REAL*\n{mensagem}"
        if not enviar_teste(mensagem_teste, thread_key=thread_key):
            print(f"GOOGLE CHAT TESTE: falha no fluxo {tipo}, mensagem {indice}/{len(mensagens)}, destino={destino}.")
            return False, indice - 1, len(mensagens), thread_key
    return True, len(mensagens), len(mensagens), thread_key


def disparar_notificacao_sistema(romaneio_dados, itens_lista):
    if HAS_PLYER:
        try:
            total_itens = len(itens_lista)
            primeiro_item = itens_lista[0]['produto'] if total_itens > 0 else "Diversos"
            loja_exibida = romaneio_dados.get('loja', '')
            fornecedor_exibido = romaneio_dados.get('fornecedor', '')
            num_rom = romaneio_dados.get('numero_romaneio', '')
            
            mensagem_detalhes = (
                f"Loja: {loja_exibida}\n"
                f"Fornecedor: {fornecedor_exibido}\n"
                f"Item Principal: {primeiro_item} (Total: {total_itens} itens)"
            )
            notification.notify(
                title=f"📋 Novo Romaneio {num_rom} Cadastrado!",
                message=mensagem_detalhes,
                app_name="HortiControl Supernova",
                timeout=10
            )
        except Exception:
            pass

    if st.session_state.get("notif_desktop_toggle", False):
        total_itens = len(itens_lista)
        num_rom = romaneio_dados.get('numero_romaneio', '')
        forn = romaneio_dados.get('fornecedor', '')
        emitir_notificacao_desktop_web(
            titulo=f"📋 Novo Romaneio {num_rom}!",
            mensagem=f"Fornecedor: {forn} | Total de itens: {total_itens}"
        )

def _normalizar_cabecalho_excel(valor):
    import unicodedata
    texto = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", texto.lower()).strip()

def _ler_excel_repositorio(nome_arquivo):
    """Lê planilhas XLSX versionadas junto do aplicativo no repositório."""
    caminho = os.path.join(os.path.dirname(os.path.abspath(__file__)), nome_arquivo)
    if not os.path.isfile(caminho):
        return []
    try:
        abas = pd.read_excel(caminho, sheet_name=None, dtype=str)
        return [df.dropna(how="all") for df in abas.values() if df is not None and not df.empty]
    except Exception as erro_excel:
        print(f"Não foi possível ler {nome_arquivo}: {type(erro_excel).__name__}: {erro_excel}")
        return []

def _achar_coluna_excel(df, tipo):
    """Identifica colunas por nomes completos e abreviados comuns nos cadastros."""
    colunas = [(col, _normalizar_cabecalho_excel(col)) for col in df.columns]

    def tem_codigo(norm):
        return "codigo" in norm or norm.startswith("cod ") or norm == "cod"

    if tipo == "nome_produto":
        # Prioriza descrição/nome do produto e evita colunas de código ou estoque.
        candidatos = []
        for original, norm in colunas:
            if any(x in norm for x in ("codigo", "cod ", "barra", "ean", "unidade", "preco", "valor", "estoque", "saldo")):
                continue
            pontos = 0
            if "produto" in norm: pontos += 5
            if "descricao" in norm or "descr" in norm: pontos += 4
            if "nome" in norm: pontos += 3
            if norm in ("item", "mercadoria"): pontos += 2
            if pontos: candidatos.append((pontos, original))
        if candidatos:
            return max(candidatos, key=lambda x: x[0])[1]

    elif tipo == "codigo_produto":
        candidatos = []
        for original, norm in colunas:
            if not tem_codigo(norm) and not any(x in norm for x in ("sku", "referencia")):
                continue
            if any(x in norm for x in ("barra", "ean", "fornecedor", "forn", "cnpj")):
                continue
            pontos = 1
            if "produto" in norm or "prod " in norm: pontos += 5
            if "interno" in norm or "item" in norm or "sku" in norm: pontos += 3
            if norm in ("codigo", "cod"): pontos += 2
            candidatos.append((pontos, original))
        if candidatos:
            return max(candidatos, key=lambda x: x[0])[1]

    elif tipo == "codigo_barras":
        for original, norm in colunas:
            if any(x in norm for x in ("barra", "ean", "gtin")):
                return original

    elif tipo == "unidade":
        for original, norm in colunas:
            if "unidade" in norm or norm in ("und", "un", "um"):
                return original

    elif tipo == "nome_fornecedor":
        candidatos = []
        for original, norm in colunas:
            if any(x in norm for x in ("codigo", "cod ", "cnpj", "cpf")):
                continue
            pontos = 0
            if "fornecedor" in norm or "forn " in norm: pontos += 5
            if "razao social" in norm or "nome fantasia" in norm: pontos += 5
            if "nome" in norm: pontos += 3
            if norm in ("empresa", "cliente"): pontos += 1
            if pontos: candidatos.append((pontos, original))
        if candidatos:
            return max(candidatos, key=lambda x: x[0])[1]

    elif tipo == "codigo_fornecedor":
        candidatos = []
        for original, norm in colunas:
            if not tem_codigo(norm):
                continue
            if any(x in norm for x in ("cnpj", "cpf", "barra")):
                continue
            pontos = 1
            if "fornecedor" in norm or "forn" in norm: pontos += 6
            if norm in ("codigo", "cod"): pontos += 2
            candidatos.append((pontos, original))
        if candidatos:
            return max(candidatos, key=lambda x: x[0])[1]
    return None


def _valor_excel_texto(valor):
    """Converte valores Excel em texto sem 'nan' ou sufixo .0 em códigos."""
    if valor is None or pd.isna(valor):
        return ""
    texto = str(valor).strip()
    if texto.lower() in ("nan", "none", "nat"):
        return ""
    if re.fullmatch(r"\d+\.0", texto):
        texto = texto[:-2]
    return texto

def _codigo_barras_planilha(valor):
    """Converte o código de barras do Excel em texto e remove os dois zeros finais."""
    texto = _valor_excel_texto(valor)
    if not texto:
        return ""
    # Excel pode devolver código numérico como 12345.0; elimina primeiro o .0.
    if re.fullmatch(r"\d+\.0", texto):
        texto = texto[:-2]
    # A coluna A contém dois zeros finais de preenchimento que devem ser removidos.
    if texto.endswith("00"):
        texto = texto[:-2]
    return texto.strip()


def _codigos_barras_equivalentes(codigo_a, codigo_b):
    """Compara EANs exatos e variações causadas por zeros no Excel/UPC."""
    a = str(codigo_a or "").strip()
    b = str(codigo_b or "").strip()
    if not a or not b:
        return False
    if a == b:
        return True
    variantes_a = {a}
    variantes_b = {b}
    if a.isdigit():
        sem_zeros = a.lstrip("0")
        if sem_zeros: variantes_a.add(sem_zeros)
        if a.endswith("00") and len(a) > 2: variantes_a.add(a[:-2])
    if b.isdigit():
        sem_zeros = b.lstrip("0")
        if sem_zeros: variantes_b.add(sem_zeros)
        if b.endswith("00") and len(b) > 2: variantes_b.add(b[:-2])
    return bool(variantes_a & variantes_b)


def _variantes_codigo_barras_busca(codigo):
    texto = str(codigo or "").strip().lower()
    if not texto:
        return set()
    variantes = {texto}
    if texto.isdigit():
        sem_zeros = texto.lstrip("0")
        if sem_zeros:
            variantes.add(sem_zeros)
        if texto.endswith("00") and len(texto) > 2:
            variantes.add(texto[:-2])
    return variantes


_PRODUTOS_BUSCA_INDICE = None


def _criar_indice_busca_produtos(produtos):
    """Cria índices exatos reutilizáveis para um catálogo imutável."""
    por_codigo = {}
    por_barra = {}
    por_descricao = {}
    por_label = {}
    barras_por_label = {}
    for indice, produto in enumerate(produtos):
        codigo = str(produto[0] or "").strip().lower()
        barra = str(produto[1] or "").strip().lower()
        descricao = str(produto[2] or "").strip().lower()
        codigo_label = produto[0] if produto[0] and str(produto[0]).strip() else "S/Cód"
        barra_label = produto[1] if produto[1] and str(produto[1]).strip() else "S/Barras"
        label = f"{codigo_label} | Barras: {barra_label} | {produto[2]}"
        por_label[label] = (produto[2], produto[3] if produto[3] else "KG")
        barras_por_label[label] = str(produto[1] or "").strip()
        if codigo:
            por_codigo.setdefault(codigo, []).append(indice)
        if descricao:
            por_descricao.setdefault(descricao, []).append(indice)
        for variante in _variantes_codigo_barras_busca(barra):
            por_barra.setdefault(variante, []).append(indice)
    return {
        "produtos": produtos,
        "codigo": {chave: tuple(valores) for chave, valores in por_codigo.items()},
        "barra": {chave: tuple(valores) for chave, valores in por_barra.items()},
        "descricao": {chave: tuple(valores) for chave, valores in por_descricao.items()},
        "por_label": por_label,
        "barras_por_label": barras_por_label,
        "nomes_keys": tuple(por_label),
    }


def _indice_busca_produtos(produtos):
    global _PRODUTOS_BUSCA_INDICE
    if _PRODUTOS_BUSCA_INDICE is None or _PRODUTOS_BUSCA_INDICE["produtos"] is not produtos:
        _PRODUTOS_BUSCA_INDICE = _criar_indice_busca_produtos(produtos)
    return _PRODUTOS_BUSCA_INDICE




def buscar_produtos_para_selecao(produtos, consulta):
    """Busca exata por códigos numéricos e parcial por nome para seletores múltiplos."""
    termo = str(consulta or "").strip()
    if not termo:
        return []
    if termo.isdigit():
        return [tuple(p[:3]) for p in buscar_produtos_exatos(produtos, termo)]
    termo_norm = termo.casefold()
    encontrados = []
    for produto in produtos:
        if (
            termo_norm in str(produto[2] or "").casefold()
            or termo_norm == str(produto[0] or "").strip().casefold()
            or termo_norm == str(produto[1] or "").strip().casefold()
        ):
            encontrados.append(tuple(produto[:3]))
            if len(encontrados) == 10:
                break
    return encontrados


def _selecionar_produto_busca(produto, chave_busca, chave_resultados, chave_selecionados, tipo_selecao):
    codigo = str(produto[0] or "").strip()
    barras = str(produto[1] or "").strip()
    nome = str(produto[2] or "").strip()
    rotulo = f"{codigo or 'S/Cód'} | Barras: {barras or 'S/Barras'} | {nome}"

    if tipo_selecao == "baixa":
        selecionado = (codigo or "S/Cód", barras or "S/Barras", nome)
    else:
        selecionado = rotulo

    selecionados = list(st.session_state.get(chave_selecionados, []))
    if selecionado not in selecionados:
        selecionados.append(selecionado)
    st.session_state[chave_selecionados] = selecionados
    st.session_state[chave_busca] = rotulo
    st.session_state[chave_resultados] = [tuple(produto[:3])]


def _buscar_produto_selecao_callback(chave_busca, chave_resultados, chave_selecionados, tipo_selecao):
    consulta = str(st.session_state.get(chave_busca, "") or "").strip()
    resultados_atuais = st.session_state.get(chave_resultados, [])
    if len(resultados_atuais) == 1:
        produto_atual = resultados_atuais[0]
        rotulo_atual = (
            f"{produto_atual[0] or 'S/Cód'} | "
            f"Barras: {produto_atual[1] or 'S/Barras'} | "
            f"{produto_atual[2]}"
        )
        if consulta == rotulo_atual:
            return
    resultados = buscar_produtos_para_selecao(carregar_produtos_cached(), consulta)
    st.session_state[chave_resultados] = resultados
    if len(resultados) == 1:
        _selecionar_produto_busca(
            resultados[0],
            chave_busca,
            chave_resultados,
            chave_selecionados,
            tipo_selecao,
        )


def buscar_produtos_exatos(produtos, consulta):
    """Busca por código interno, barras equivalentes ou descrição exata."""
    consulta_norm = str(consulta or "").strip().lower()
    if not consulta_norm or not produtos:
        return []
    # O índice é preparado junto com o catálogo e reutilizado sem percorrê-lo novamente.
    indice = _indice_busca_produtos(produtos)
    encontrados = set(indice["codigo"].get(consulta_norm, ()))
    encontrados.update(indice["descricao"].get(consulta_norm, ()))
    for variante in _variantes_codigo_barras_busca(consulta_norm):
        encontrados.update(indice["barra"].get(variante, ()))
    return [indice["produtos"][i] for i in sorted(encontrados)]


@st.cache_resource(ttl=3600, show_spinner=False)
def carregar_produtos_cached():
    inicio = time_module.perf_counter()
    produtos_excel = []
    # Colunas fixas informadas na planilha:
    # A = código de barras; C = código interno; E = descrição completa.
    for nome_arquivo in ("PRODUTOS.xlsx", "PRODUTO ESTOQUE.xlsx"):
        for df in _ler_excel_repositorio(nome_arquivo):
            if len(df.columns) < 5:
                continue
            c_bar, c_cod, c_nome = df.columns[0], df.columns[2], df.columns[4]
            c_un = _achar_coluna_excel(df, "unidade")
            valores_barra = df[c_bar].tolist()
            valores_codigo = df[c_cod].tolist()
            valores_nome = df[c_nome].tolist()
            valores_unidade = df[c_un].tolist() if c_un is not None else ["KG"] * len(df)
            for raw_barra, raw_codigo, raw_nome, raw_unidade in zip(
                valores_barra, valores_codigo, valores_nome, valores_unidade
            ):
                nome = _valor_excel_texto(raw_nome)
                if not nome or nome.lower() in ("nan", "none", "produto", "descrição", "descricao"):
                    continue
                cod = _valor_excel_texto(raw_codigo)
                bar = _codigo_barras_planilha(raw_barra)
                un = _valor_excel_texto(raw_unidade).upper() if c_un is not None else "KG"
                if not un or un.lower() == "nan":
                    un = "KG"
                produtos_excel.append((cod, bar, nome, un))

    # Produtos do Excel são priorizados, pois contêm a descrição e os códigos corretos.
    produtos = list(produtos_excel)
    conn, db_type = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT codigo_produto, codigo_barras, nome, unidade_padrao FROM produtos ORDER BY nome ASC")
        produtos.extend(cursor.fetchall())
    finally:
        conn.close()

    # Deduplica preferencialmente por código interno; complementa campos ausentes.
    unicos = {}
    for p in produtos:
        p = tuple(_valor_excel_texto(v) if i < 3 else (v or "KG") for i, v in enumerate(p))
        cod, bar, nome, un = p
        chave = ("cod", str(cod).strip()) if cod else (("bar", str(bar).strip()) if bar else ("nome", _normalizar_cabecalho_excel(nome)))
        if not chave[-1]:
            continue
        if chave not in unicos:
            unicos[chave] = (cod, bar, nome, un)
        else:
            atual = list(unicos[chave])
            # Substitui linhas-placeholder da planilha quando houver um cadastro
            # completo com o mesmo código interno (ex.: CORRIJA-ME -> MAMAO KG).
            nome_atual_norm = _normalizar_cabecalho_excel(atual[2])
            nome_novo_norm = _normalizar_cabecalho_excel(nome)
            nome_atual_placeholder = nome_atual_norm in {"corrija me", "corrigir me"}
            nome_novo_valido = bool(nome_novo_norm) and nome_novo_norm not in {"corrija me", "corrigir me"}
            if nome_atual_placeholder and nome_novo_valido:
                for i in (1, 2, 3):
                    if p[i]:
                        atual[i] = p[i]
            else:
                # Mantém a descrição válida do Excel e completa campos ausentes.
                for i in (0, 1, 3):
                    if not atual[i] and p[i]:
                        atual[i] = p[i]
                if nome and (not atual[2] or str(atual[2]).isdigit()):
                    atual[2] = nome
            unicos[chave] = tuple(atual)
    resultado = tuple(sorted(unicos.values(), key=lambda p: str(p[2]).casefold()))
    global _PRODUTOS_BUSCA_INDICE
    _PRODUTOS_BUSCA_INDICE = _criar_indice_busca_produtos(resultado)
    print(
        f"[PERF] Catálogo de produtos carregado em "
        f"{(time_module.perf_counter() - inicio) * 1000:.0f} ms; {len(resultado)} produtos"
    )
    return resultado


@st.cache_data(ttl=300, show_spinner=False)
def carregar_fornecedores_cached():
    fornecedores_excel = []
    # Colunas fixas informadas: A = código do fornecedor; B = nome completo.
    for df in _ler_excel_repositorio("FORNECEDORES.xlsx"):
        if len(df.columns) < 2:
            continue
        c_cod, c_nome = df.columns[0], df.columns[1]
        for _, row in df.iterrows():
            nome = _valor_excel_texto(row.get(c_nome, ""))
            cod = _valor_excel_texto(row.get(c_cod, ""))
            if not nome or nome.lower() in ("nan", "none", "fornecedor", "nome"):
                continue
            fornecedores_excel.append((nome, cod))

    # Excel vem primeiro para priorizar o nome/código da planilha.
    fornecedores = list(fornecedores_excel)
    conn, db_type = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT nome, codigo_fornecedor FROM fornecedores ORDER BY nome ASC")
        fornecedores.extend(cursor.fetchall())
    finally:
        conn.close()

    unicos = {}
    for f in fornecedores:
        nome = _valor_excel_texto(f[0])
        cod = _valor_excel_texto(f[1])
        if not nome:
            continue
        chave = ("cod", cod) if cod else ("nome", _normalizar_cabecalho_excel(nome))
        if not chave[-1]:
            continue
        if chave not in unicos:
            unicos[chave] = (nome, cod)
        else:
            atual = list(unicos[chave])
            if not atual[1] and cod:
                atual[1] = cod
            unicos[chave] = tuple(atual)
    return sorted(unicos.values(), key=lambda f: str(f[0]).casefold())

@st.cache_data(ttl=120, show_spinner=False)
@_fallback_ultimo_valor_bom
def _carregar_romaneios_e_totais_cached():
    conn, _ = get_db_connection()
    try:
        df_rom = pd.read_sql_query("SELECT id, numero_romaneio, loja, loja_origem, loja_destino, data_recebimento, fornecedor, codigo_fornecedor, telefone_fornecedor, conferente, pagamento_a_vista, data_pagamento, caminho_foto, assinatura_conferente, assinatura_entregador, status_nota, tipo_operacao, observacoes, CASE WHEN LENGTH(COALESCE(foto_b64,'')) > 10 THEN 1 ELSE 0 END AS tem_anexo FROM romaneios ORDER BY id DESC", conn)
        df_all_itens = pd.read_sql_query("SELECT romaneio_id, SUM(valor_total) as valor_total_rom FROM romaneio_itens GROUP BY romaneio_id", conn)
        return df_rom, df_all_itens
    finally:
        conn.close()

@st.cache_data(ttl=120, show_spinner=False)
@_fallback_ultimo_valor_bom
def _carregar_bonificacoes_cached():
    conn, _ = get_db_connection()
    try:
        return pd.read_sql_query("SELECT id, numero_nota, loja, data_entrada, valor_bonificacao, status, produto_hortifruti, caminho_anexo, tipo_bonificacao, CASE WHEN LENGTH(COALESCE(anexo_b64,'')) > 10 THEN 1 ELSE 0 END AS tem_anexo FROM bonificacoes ORDER BY id DESC", conn)
    finally:
        conn.close()

@st.cache_data(ttl=120, show_spinner=False)
@_fallback_ultimo_valor_bom
def _carregar_baixas_avarias_cached():
    conn, _ = get_db_connection()
    try:
        return pd.read_sql_query("SELECT id, loja_baixa, data_baixa, ref_bon_transferen, nf_baixa, nf_b_entrada, produto_hortifruti, quantidade_kg_cx, valor_total_avaria, saldo_restante_nota, saldo_total_disponivel, CASE WHEN LENGTH(COALESCE(nf_baixa_b64,'')) > 10 THEN 1 ELSE 0 END AS tem_anexo FROM baixas_avarias ORDER BY id DESC", conn)
    finally:
        conn.close()

def _ler_consulta_bi(conn, nome, sql):
    inicio = time_module.perf_counter()
    resultado = pd.read_sql_query(sql, conn)
    duracao_ms = (time_module.perf_counter() - inicio) * 1000
    print(f"[PERF] BI consulta {nome}: {duracao_ms:.0f} ms; {len(resultado)} linhas")
    return resultado

@st.cache_data(ttl=90, show_spinner=False)
@_fallback_ultimo_valor_bom
def _carregar_dados_baixa_operacional_cached():
    conn, _ = get_db_connection()
    try:
        df_hist = pd.read_sql_query(
            "SELECT loja_baixa, nf_b_entrada, ref_bon_transferen, valor_total_avaria FROM baixas_avarias",
            conn,
        )
        df_bonf = pd.read_sql_query(
            "SELECT id, numero_nota, valor_bonificacao, status, loja, produto_hortifruti, tipo_bonificacao FROM bonificacoes ORDER BY id DESC",
            conn,
        )
        return df_hist, df_bonf
    finally:
        conn.close()


@st.cache_data(ttl=120, show_spinner=False)
@_fallback_ultimo_valor_bom
def _carregar_bi_recebimento_cached():
    conn, _ = get_db_connection()
    try:
        inicio = time_module.perf_counter()
        dados = (
            _ler_consulta_bi(
                conn,
                "opções de romaneio",
                "SELECT 'loja' AS tipo, loja AS valor FROM romaneios WHERE loja IS NOT NULL "
                "UNION SELECT 'destino', loja_destino FROM romaneios WHERE loja_destino IS NOT NULL "
                "UNION SELECT 'data', data_recebimento FROM romaneios WHERE data_recebimento IS NOT NULL "
                "UNION SELECT 'fornecedor', fornecedor FROM romaneios WHERE fornecedor IS NOT NULL "
                "UNION SELECT 'conferente', conferente FROM romaneios WHERE conferente IS NOT NULL",
            ),
            _ler_consulta_bi(conn, "opções de produtos", build_product_options_query()),
        )
        print(f"[PERF] Opções BI recebimento em {(time_module.perf_counter() - inicio) * 1000:.0f} ms")
        return dados
    finally:
        conn.close()

@st.cache_data(ttl=90, show_spinner=False)
@_fallback_ultimo_valor_bom
def _consultar_dados_recebimento_bi(filtros):
    conn, db_type = get_db_connection()
    try:
        inicio = time_module.perf_counter()
        ph = "%s" if db_type == "postgres" else "?"
        data_r = (
            "TO_DATE(SPLIT_PART(COALESCE(r.data_recebimento, ''), ' ', 1), 'DD/MM/YYYY')"
            if db_type == "postgres"
            else "DATE(SUBSTR(r.data_recebimento, 7, 4) || '-' || SUBSTR(r.data_recebimento, 4, 2) || '-' || SUBSTR(r.data_recebimento, 1, 2))"
        )
        data_b = (
            "TO_DATE(SPLIT_PART(COALESCE(data_baixa, ''), ' ', 1), 'DD/MM/YYYY')"
            if db_type == "postgres"
            else "DATE(SUBSTR(data_baixa, 7, 4) || '-' || SUBSTR(data_baixa, 4, 2) || '-' || SUBSTR(data_baixa, 1, 2))"
        )
        tipo, loja, produto, data_inicio, data_fim, fornecedor, conferente = filtros
        where_r, params_r = [], []
        if tipo != "TODOS OS TIPOS":
            where_r.append(f"LOWER(COALESCE(r.tipo_operacao, '')) LIKE LOWER({ph})")
            params_r.append(f"%{tipo}%")
        if loja != "TODAS AS LOJAS":
            where_r.append(f"(LOWER(COALESCE(r.loja, '')) LIKE LOWER({ph}) OR LOWER(COALESCE(r.loja_destino, '')) LIKE LOWER({ph}))")
            params_r.extend((f"%{loja}%", f"%{loja}%"))
        if produto != "TODOS OS PRODUTOS":
            where_r.append(f"TRIM(i.produto) = {ph}")
            params_r.append(produto)
        if fornecedor != "TODOS OS FORNECEDORES":
            where_r.append(f"COALESCE(r.fornecedor, '') = {ph}")
            params_r.append(fornecedor)
        if conferente != "TODOS OS CONFERENTES":
            where_r.append(f"COALESCE(r.conferente, '') = {ph}")
            params_r.append(conferente)
        if data_inicio and data_fim:
            where_r.append(f"{data_r} BETWEEN {ph} AND {ph}")
            params_r.extend((data_inicio, data_fim))

        where_b, params_b = [], []
        if loja != "TODAS AS LOJAS":
            where_b.append(f"LOWER(COALESCE(loja_baixa, '')) LIKE LOWER({ph})")
            params_b.append(f"%{loja}%")
        if produto != "TODOS OS PRODUTOS":
            where_b.append(f"produto_hortifruti = {ph}")
            params_b.append(produto)
        if data_inicio and data_fim:
            where_b.append(f"{data_b} BETWEEN {ph} AND {ph}")
            params_b.extend((data_inicio, data_fim))

        where_r_sql = f" WHERE {' AND '.join(where_r)}" if where_r else ""
        where_b_sql = f" WHERE {' AND '.join(where_b)}" if where_b else ""
        query_r = f"""
            SELECT i.romaneio_id, i.produto, i.quantidade, i.unidade, i.valor_unitario, i.valor_total,
                   r.id, r.numero_romaneio, r.loja, r.loja_origem, r.loja_destino,
                   r.data_recebimento, r.fornecedor, r.codigo_fornecedor, r.conferente,
                   r.pagamento_a_vista, r.data_pagamento, r.status_nota, r.tipo_operacao, r.observacoes
            FROM romaneio_itens i JOIN romaneios r ON r.id = i.romaneio_id
            {where_r_sql}
        """
        query_b = f"""
            SELECT id, loja_baixa, data_baixa, produto_hortifruti,
                   quantidade_kg_cx, valor_total_avaria
            FROM baixas_avarias{where_b_sql}
        """
        df_receb = pd.read_sql_query(query_r, conn, params=tuple(params_r))
        df_baixas = pd.read_sql_query(query_b, conn, params=tuple(params_b))
        print(
            f"[PERF] BI recebimento filtrado: {(time_module.perf_counter() - inicio) * 1000:.0f} ms; "
            f"{len(df_receb)} itens, {len(df_baixas)} baixas"
        )
        return df_receb, df_baixas
    finally:
        conn.close()

@st.cache_data(ttl=120, show_spinner=False)
@_fallback_ultimo_valor_bom
def _carregar_bi_bonificacoes_cached():
    conn, _ = get_db_connection()
    try:
        inicio = time_module.perf_counter()
        dados = (
            _ler_consulta_bi(
                conn,
                "lojas do BI de bonificações",
                "SELECT loja AS valor FROM bonificacoes WHERE loja IS NOT NULL "
                "UNION SELECT loja_baixa FROM baixas_avarias WHERE loja_baixa IS NOT NULL ORDER BY valor",
            ),
            _ler_consulta_bi(
                conn,
                "produtos do BI de bonificações",
                "SELECT produto_hortifruti AS valor FROM bonificacoes WHERE produto_hortifruti IS NOT NULL "
                "UNION SELECT produto_hortifruti FROM baixas_avarias WHERE produto_hortifruti IS NOT NULL ORDER BY valor",
            ),
        )
        print(f"[PERF] Opções BI bonificações em {(time_module.perf_counter() - inicio) * 1000:.0f} ms")
        return dados
    finally:
        conn.close()

@st.cache_data(ttl=90, show_spinner=False)
@_fallback_ultimo_valor_bom
def _consultar_dados_bonificacoes_bi(filtros):
    conn, db_type = get_db_connection()
    try:
        inicio = time_module.perf_counter()
        ph = "%s" if db_type == "postgres" else "?"
        data_bonf = (
            "TO_DATE(SPLIT_PART(COALESCE(data_entrada, ''), ' ', 1), 'DD/MM/YYYY')"
            if db_type == "postgres"
            else "DATE(SUBSTR(data_entrada, 7, 4) || '-' || SUBSTR(data_entrada, 4, 2) || '-' || SUBSTR(data_entrada, 1, 2))"
        )
        data_baixa = (
            "TO_DATE(SPLIT_PART(COALESCE(data_baixa, ''), ' ', 1), 'DD/MM/YYYY')"
            if db_type == "postgres"
            else "DATE(SUBSTR(data_baixa, 7, 4) || '-' || SUBSTR(data_baixa, 4, 2) || '-' || SUBSTR(data_baixa, 1, 2))"
        )
        loja, produto, tipo, periodo = filtros
        hoje = datetime.now(ZoneInfo("America/Manaus")).date()
        data_minima = None
        if periodo == "Últimos 30 dias":
            data_minima = hoje - timedelta(days=30)
        elif periodo == "Últimos 90 dias":
            data_minima = hoje - timedelta(days=90)
        elif periodo == "Ano Atual":
            data_minima = date(hoje.year, 1, 1)

        where_bonf, params_bonf = [], []
        if loja != "TODAS AS LOJAS":
            where_bonf.append(f"loja = {ph}")
            params_bonf.append(loja)
        if produto != "TODOS OS PRODUTOS":
            where_bonf.append(f"produto_hortifruti = {ph}")
            params_bonf.append(produto)
        if tipo != "TODOS":
            where_bonf.append(f"tipo_bonificacao = {ph}")
            params_bonf.append(tipo)
        if data_minima:
            where_bonf.append(f"{data_bonf} >= {ph}")
            params_bonf.append(data_minima)

        where_baixas, params_baixas = [], []
        if loja != "TODAS AS LOJAS":
            where_baixas.append(f"loja_baixa = {ph}")
            params_baixas.append(loja)
        if produto != "TODOS OS PRODUTOS":
            where_baixas.append(f"produto_hortifruti = {ph}")
            params_baixas.append(produto)
        if data_minima:
            where_baixas.append(f"{data_baixa} >= {ph}")
            params_baixas.append(data_minima)

        where_bonf_sql = f" WHERE {' AND '.join(where_bonf)}" if where_bonf else ""
        where_baixas_sql = f" WHERE {' AND '.join(where_baixas)}" if where_baixas else ""
        df_bonf = pd.read_sql_query(
            "SELECT id, loja, data_entrada, valor_bonificacao, status, produto_hortifruti, tipo_bonificacao "
            f"FROM bonificacoes{where_bonf_sql} ORDER BY id DESC",
            conn,
            params=tuple(params_bonf),
        )
        df_baixas = pd.read_sql_query(
            "SELECT id, loja_baixa, data_baixa, produto_hortifruti, quantidade_kg_cx, valor_total_avaria "
            f"FROM baixas_avarias{where_baixas_sql} ORDER BY id DESC",
            conn,
            params=tuple(params_baixas),
        )
        print(f"[PERF] BI bonificações filtrado em {(time_module.perf_counter() - inicio) * 1000:.0f} ms")
        return df_bonf, df_baixas
    finally:
        conn.close()

@st.cache_data(ttl=120, show_spinner=False)
@_fallback_ultimo_valor_bom
def _carregar_bi_trocas_cached():
    conn, _ = get_db_connection()
    try:
        inicio = time_module.perf_counter()
        opcoes = _ler_consulta_bi(
            conn,
            "opções de trocas",
            "SELECT DISTINCT setor_loja, fornecedor, status FROM troca_avarias",
        )
        print(f"[PERF] Opções BI trocas em {(time_module.perf_counter() - inicio) * 1000:.0f} ms")
        return opcoes
    finally:
        conn.close()

@st.cache_data(ttl=90, show_spinner=False)
@_fallback_ultimo_valor_bom
def _consultar_dados_trocas_bi(filtros):
    conn, db_type = get_db_connection()
    try:
        inicio = time_module.perf_counter()
        ph = "%s" if db_type == "postgres" else "?"
        data_operacao = (
            "TO_DATE(SPLIT_PART(COALESCE(t.data_operacao, ''), ' ', 1), 'DD/MM/YYYY')"
            if db_type == "postgres"
            else "DATE(SUBSTR(t.data_operacao, 7, 4) || '-' || SUBSTR(t.data_operacao, 4, 2) || '-' || SUBSTR(t.data_operacao, 1, 2))"
        )
        loja, fornecedor, status, periodo = filtros
        hoje = datetime.now(ZoneInfo("America/Manaus")).date()
        data_minima = None
        if periodo == "Últimos 30 dias":
            data_minima = hoje - timedelta(days=30)
        elif periodo == "Últimos 90 dias":
            data_minima = hoje - timedelta(days=90)
        elif periodo == "Ano atual":
            data_minima = date(hoje.year, 1, 1)

        where, params = [], []
        if loja != "TODAS AS LOJAS":
            where.append(f"t.setor_loja = {ph}")
            params.append(loja)
        if fornecedor != "TODOS OS FORNECEDORES":
            where.append(f"t.fornecedor = {ph}")
            params.append(fornecedor)
        if status != "TODOS OS STATUS":
            where.append(f"COALESCE(t.status, 'Troca pendente') = {ph}")
            params.append(status)
        if data_minima:
            where.append(f"{data_operacao} >= {ph}")
            params.append(data_minima)
        where_sql = f" WHERE {' AND '.join(where)}" if where else ""
        df_trocas = pd.read_sql_query(
            "SELECT t.id, t.numero_controle, t.data_operacao, t.setor_loja, t.fornecedor, "
            "t.codigo_fornecedor, t.conferente, t.observacoes, "
            "COALESCE(t.status, 'Troca pendente') AS status, t.criado_em "
            f"FROM troca_avarias t{where_sql} ORDER BY t.id DESC",
            conn,
            params=tuple(params),
        )
        total_quantidade = pd.read_sql_query(
            "SELECT COALESCE(SUM(i.quantidade), 0) AS total "
            "FROM troca_avarias_itens i JOIN troca_avarias t ON t.id = i.troca_id"
            f"{where_sql}",
            conn,
            params=tuple(params),
        ).iloc[0]["total"]
        print(
            f"[PERF] BI trocas filtrado: {(time_module.perf_counter() - inicio) * 1000:.0f} ms; "
            f"{len(df_trocas)} controles"
        )
        return df_trocas, float(total_quantidade or 0)
    finally:
        conn.close()

def _limpar_cache_bi():
    for carregador in (
        _carregar_bi_recebimento_cached,
        _carregar_bi_bonificacoes_cached,
        _carregar_bi_trocas_cached,
        _consultar_dados_recebimento_bi,
        _consultar_dados_bonificacoes_bi,
        _consultar_dados_trocas_bi,
    ):
        carregador.clear()

def remover_fundo_branco(caminho_imagem):
    if not caminho_imagem or not os.path.exists(caminho_imagem):
        return caminho_imagem
    try:
        img = Image.open(caminho_imagem).convert("RGBA")
        datas = list(img.getdata())
        newData = []
        for item in datas:
            if item[0] > 180 and item[1] > 180 and item[2] > 180:
                newData.append((255, 255, 255, 0))
            else:
                newData.append(item)
        img.putdata(newData)
        caminho_transparente = caminho_imagem.replace(".png", "_transp.png")
        img.save(caminho_transparente, "PNG")
        return caminho_transparente
    except Exception:
        return caminho_imagem

def exibir_foto_modal(caminho_foto, b64_foto=None):
    if b64_foto:
        try:
            img_data = base64.b64decode(b64_foto)
            if img_data.startswith(b'%PDF'):
                st.success("📄 Documento PDF identificado.")
                st.download_button(
                    label="📥 Baixar / Visualizar PDF Anexado",
                    data=img_data,
                    file_name="documento_anexado.pdf",
                    mime="application/pdf"
                )
                return
            else:
                st.image(img_data, use_container_width=True)
                return
        except Exception:
            pass

    caminho_foto_resolvido = _resolver_caminho_upload(caminho_foto)

    if caminho_foto_resolvido and caminho_foto_resolvido.lower().endswith('.pdf'):
        if os.path.exists(caminho_foto_resolvido):
            with open(caminho_foto_resolvido, "rb") as f_pdf:
                pdf_bytes = f_pdf.read()
            st.success("📄 Documento PDF identificado.")
            st.download_button(
                label="📥 Baixar / Visualizar PDF Anexado",
                data=pdf_bytes,
                file_name=os.path.basename(caminho_foto_resolvido),
                mime="application/pdf"
            )
            return

    if caminho_foto_resolvido and os.path.exists(caminho_foto_resolvido):
        try:
            st.image(caminho_foto_resolvido, use_container_width=True)
            return
        except Exception:
            pass
            
    st.warning("Arquivo de anexo não encontrado no servidor ou formato inválido.")

def desenhar_fundo_pdf(canvas_doc, doc_obj):
    logo_p = buscar_caminho_logo_empresa() or buscar_caminho_logo()
    if logo_p and os.path.exists(logo_p):
        try:
            canvas_doc.saveState()
            canvas_doc.setFillAlpha(0.12)
            w_pg, h_pg = doc_obj.pagesize
            w_img, h_img = 320, 220
            x = (w_pg - w_img) / 2
            y = (h_pg / 2) + 40
            canvas_doc.drawImage(logo_p, x, y, width=w_img, height=h_img, mask='auto', preserveAspectRatio=True)
            canvas_doc.restoreState()
        except Exception:
            canvas_doc.restoreState()

def _aplicar_mascara_data_str(valor):
    digitos = "".join(filter(str.isdigit, str(valor or "")))[:8]
    if len(digitos) <= 2:
        return digitos
    if len(digitos) <= 4:
        return f"{digitos[:2]}/{digitos[2:]}"
    return f"{digitos[:2]}/{digitos[2:4]}/{digitos[4:]}"

def seletor_data_unificado(label_titulo, key_prefix, dentro_de_form=False):
    hoje = datetime.now(ZoneInfo("America/Manaus"))
    st.markdown(f"**{label_titulo}**")
    txt_key = f"{key_prefix}_date_text_input"
    if txt_key not in st.session_state:
        st.session_state[txt_key] = hoje.strftime("%d/%m/%Y")

    def _formatar_data_digitada():
        st.session_state[txt_key] = _aplicar_mascara_data_str(st.session_state.get(txt_key, ""))

    if dentro_de_form:
        data_txt = st.text_input(
            label_titulo,
            key=txt_key,
            max_chars=10,
            placeholder="",
            label_visibility="collapsed"
        )
        data_txt_fmt = _aplicar_mascara_data_str(data_txt)
    else:
        data_txt = st.text_input(
            label_titulo,
            key=txt_key,
            max_chars=10,
            placeholder="",
            on_change=_formatar_data_digitada,
            label_visibility="collapsed"
        )
        data_txt_fmt = str(data_txt).strip()

    try:
        return datetime.strptime(data_txt_fmt.strip(), "%d/%m/%Y").date()
    except Exception:
        return None

@st.cache_resource(show_spinner=False)
def garantir_tabela_configuracoes_dispositivo():
    """Cria uma vez por processo a tabela de preferências visuais do navegador."""
    conn, db_type = get_db_connection()
    try:
        cur = conn.cursor()
        if db_type == "postgres":
            cur.execute("""
                CREATE TABLE IF NOT EXISTS configuracoes_dispositivo (
                    device_id VARCHAR(64) PRIMARY KEY,
                    fonte_cor VARCHAR(20) NOT NULL DEFAULT '#F8FAFC',
                    fonte_tamanho INTEGER NOT NULL DEFAULT 16,
                    atualizado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
        else:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS configuracoes_dispositivo (
                    device_id TEXT PRIMARY KEY,
                    fonte_cor TEXT NOT NULL DEFAULT '#F8FAFC',
                    fonte_tamanho INTEGER NOT NULL DEFAULT 16,
                    atualizado_em TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)
        conn.commit()
    finally:
        conn.close()
    return True


@st.cache_data(ttl=120, show_spinner=False)
def carregar_configuracoes_dispositivo(device_id):
    padrao = {"fonte_cor": "#F8FAFC", "fonte_tamanho": 16}
    conn, db_type = get_db_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT fonte_cor, fonte_tamanho FROM configuracoes_dispositivo WHERE device_id = %s" if db_type == "postgres" else
            "SELECT fonte_cor, fonte_tamanho FROM configuracoes_dispositivo WHERE device_id = ?",
            (device_id,)
        )
        row = cur.fetchone()
        if row:
            cor = str(row[0] or padrao["fonte_cor"])
            tamanho = max(12, min(24, int(row[1] or 16)))
            return {"fonte_cor": cor, "fonte_tamanho": tamanho}
        return padrao
    finally:
        conn.close()


def salvar_configuracoes_dispositivo(device_id, fonte_cor, fonte_tamanho):
    conn, db_type = get_db_connection()
    try:
        cur = conn.cursor()
        if db_type == "postgres":
            cur.execute("""
                INSERT INTO configuracoes_dispositivo (device_id, fonte_cor, fonte_tamanho, atualizado_em)
                VALUES (%s, %s, %s, CURRENT_TIMESTAMP)
                ON CONFLICT (device_id) DO UPDATE SET
                    fonte_cor = EXCLUDED.fonte_cor,
                    fonte_tamanho = EXCLUDED.fonte_tamanho,
                    atualizado_em = CURRENT_TIMESTAMP
            """, (device_id, fonte_cor, int(fonte_tamanho)))
        else:
            cur.execute("""
                INSERT INTO configuracoes_dispositivo (device_id, fonte_cor, fonte_tamanho, atualizado_em)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(device_id) DO UPDATE SET
                    fonte_cor = excluded.fonte_cor,
                    fonte_tamanho = excluded.fonte_tamanho,
                    atualizado_em = CURRENT_TIMESTAMP
            """, (device_id, fonte_cor, int(fonte_tamanho)))
        conn.commit()
        carregar_configuracoes_dispositivo.clear()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@st.cache_resource(show_spinner=False)
def init_db():
    conn, db_type = get_db_connection()
    try:
        cursor = conn.cursor()
        if db_type == "postgres":
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS usuarios (
                id SERIAL PRIMARY KEY,
                nome VARCHAR(255) NOT NULL,
                login VARCHAR(255) UNIQUE NOT NULL,
                senha VARCHAR(255) NOT NULL,
                perfil VARCHAR(255) NOT NULL,
                tema_bg VARCHAR(255) DEFAULT 'Logomarca Oficial Supernova',
                notif_desktop INTEGER DEFAULT 0,
                custom_bg_b64 TEXT,
                loja_atribuida VARCHAR(255) DEFAULT '',
                menus_permitidos TEXT DEFAULT ''
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS wallpapers (
                id SERIAL PRIMARY KEY,
                nome VARCHAR(255) UNIQUE NOT NULL,
                b64_dados TEXT NOT NULL
            )
            """)
            try:
                cursor.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS tema_bg VARCHAR(255) DEFAULT 'Logomarca Oficial Supernova'")
                cursor.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS notif_desktop INTEGER DEFAULT 0")
                cursor.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS custom_bg_b64 TEXT")
                cursor.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS loja_atribuida VARCHAR(255) DEFAULT ''")
                cursor.execute("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS menus_permitidos TEXT DEFAULT ''")
            except Exception:
                pass

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS produtos (
                id SERIAL PRIMARY KEY,
                codigo_barras VARCHAR(255),
                codigo_produto VARCHAR(255) UNIQUE,
                nome VARCHAR(255) UNIQUE NOT NULL,
                unidade_padrao VARCHAR(50) NOT NULL
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS fornecedores (
                id SERIAL PRIMARY KEY,
                codigo_fornecedor VARCHAR(255) UNIQUE,
                cnpj VARCHAR(255),
                nome VARCHAR(255) UNIQUE NOT NULL
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS romaneios (
                id SERIAL PRIMARY KEY,
                numero_romaneio VARCHAR(255) UNIQUE NOT NULL,
                loja VARCHAR(255) NOT NULL,
                loja_origem VARCHAR(255),
                loja_destino VARCHAR(255),
                data_recebimento VARCHAR(50) NOT NULL,
                fornecedor VARCHAR(255),
                codigo_fornecedor VARCHAR(255),
                telefone_fornecedor VARCHAR(255),
                conferente VARCHAR(255) NOT NULL,
                pagamento_a_vista VARCHAR(50) NOT NULL,
                data_pagamento VARCHAR(50),
                caminho_foto TEXT,
                assinatura_conferente TEXT,
                assinatura_entregador TEXT,
                status_nota VARCHAR(50) DEFAULT 'Pendente',
                tipo_operacao VARCHAR(50) DEFAULT 'Compra',
                observacoes TEXT,
                foto_b64 TEXT,
                ass_conf_b64 TEXT,
                ass_ent_b64 TEXT
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS romaneio_itens (
                id SERIAL PRIMARY KEY,
                romaneio_id INTEGER NOT NULL REFERENCES romaneios(id) ON DELETE CASCADE,
                produto VARCHAR(255) NOT NULL,
                quantidade REAL NOT NULL,
                unidade VARCHAR(50) NOT NULL,
                valor_unitario REAL,
                valor_total REAL
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS bonificacoes (
                id SERIAL PRIMARY KEY,
                numero_nota VARCHAR(255) NOT NULL,
                loja VARCHAR(255) NOT NULL,
                data_entrada VARCHAR(50) NOT NULL,
                valor_bonificacao REAL NOT NULL,
                status VARCHAR(100) NOT NULL,
                produto_hortifruti TEXT NOT NULL,
                caminho_anexo TEXT,
                tipo_bonificacao VARCHAR(100) DEFAULT 'Bonificação',
                anexo_b64 TEXT
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS baixas_avarias (
                id SERIAL PRIMARY KEY,
                loja_baixa VARCHAR(255) NOT NULL,
                data_baixa VARCHAR(50) NOT NULL,
                ref_bon_transferen VARCHAR(255) NOT NULL,
                nf_baixa TEXT,
                nf_b_entrada VARCHAR(255) NOT NULL,
                produto_hortifruti VARCHAR(255) NOT NULL,
                quantidade_kg_cx REAL NOT NULL,
                valor_total_avaria REAL NOT NULL,
                saldo_restante_nota REAL NOT NULL,
                saldo_total_disponivel REAL NOT NULL,
                nf_baixa_b64 TEXT
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS troca_avarias (
                id SERIAL PRIMARY KEY,
                numero_controle VARCHAR(100) UNIQUE NOT NULL,
                data_operacao VARCHAR(50) NOT NULL,
                setor_loja VARCHAR(255) NOT NULL,
                fornecedor VARCHAR(255) NOT NULL,
                conferente VARCHAR(255) NOT NULL,
                observacoes TEXT,
                assinatura_responsavel_b64 TEXT NOT NULL,
                assinatura_fornecedor_b64 TEXT NOT NULL,
                criado_em TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS troca_avarias_itens (
                id SERIAL PRIMARY KEY,
                troca_id INTEGER NOT NULL REFERENCES troca_avarias(id) ON DELETE CASCADE,
                codigo_produto VARCHAR(255),
                descricao_produto VARCHAR(500) NOT NULL,
                quantidade REAL NOT NULL,
                unidade VARCHAR(50) NOT NULL
            )
            """)
            try:
                cursor.execute("ALTER TABLE bonificacoes ADD COLUMN IF NOT EXISTS anexo_b64 TEXT")
                cursor.execute("ALTER TABLE bonificacoes ALTER COLUMN produto_hortifruti TYPE TEXT")
                cursor.execute("ALTER TABLE romaneios ADD COLUMN IF NOT EXISTS foto_b64 TEXT")
                cursor.execute("ALTER TABLE baixas_avarias ADD COLUMN IF NOT EXISTS nf_baixa_b64 TEXT")
            except Exception:
                pass

            for _sql_troca_mig in [
                "ALTER TABLE troca_avarias ADD COLUMN IF NOT EXISTS codigo_fornecedor VARCHAR(255)",
                "ALTER TABLE troca_avarias ADD COLUMN IF NOT EXISTS status VARCHAR(50) DEFAULT 'Troca pendente'",
                "ALTER TABLE troca_avarias ADD COLUMN IF NOT EXISTS numero_romaneio VARCHAR(255)"
            ]:
                try:
                    cursor.execute(_sql_troca_mig)
                except Exception:
                    pass
            cursor.execute("UPDATE troca_avarias SET status = 'Troca realizada' WHERE status = 'Trocado'")
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS troca_avarias_historico (
                    id SERIAL PRIMARY KEY,
                    troca_id INTEGER NOT NULL REFERENCES troca_avarias(id) ON DELETE CASCADE,
                    status_anterior VARCHAR(100),
                    status_novo VARCHAR(100) NOT NULL,
                    alterado_por VARCHAR(255) NOT NULL,
                    data_hora TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    observacao TEXT
                )
            """)
            cursor.execute("SELECT * FROM usuarios WHERE login = %s", ('908',))
            usr_adm = cursor.fetchone()
            senha_hash_adm = gerar_hash_senha('0332')
            if not usr_adm:
                cursor.execute(
                    "INSERT INTO usuarios (nome, login, senha, perfil, tema_bg, notif_desktop) VALUES (%s, %s, %s, %s, %s, %s)",
                    ('Administrador', '908', senha_hash_adm, 'Gestor', 'Logomarca Oficial Supernova', 0)
                )
        else:
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                login TEXT UNIQUE NOT NULL,
                senha TEXT NOT NULL,
                perfil TEXT NOT NULL,
                tema_bg TEXT DEFAULT 'Logomarca Oficial Supernova',
                notif_desktop INTEGER DEFAULT 0,
                custom_bg_b64 TEXT,
                loja_atribuida VARCHAR(255) DEFAULT '',
                menus_permitidos TEXT DEFAULT ''
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS wallpapers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT UNIQUE NOT NULL,
                b64_dados TEXT NOT NULL
            )
            """)
            try:
                cursor.execute("ALTER TABLE usuarios ADD COLUMN tema_bg TEXT DEFAULT 'Logomarca Oficial Supernova'")
                cursor.execute("ALTER TABLE usuarios ADD COLUMN notif_desktop INTEGER DEFAULT 0")
                cursor.execute("ALTER TABLE usuarios ADD COLUMN custom_bg_b64 TEXT")
                cursor.execute("ALTER TABLE usuarios ADD COLUMN loja_atribuida TEXT DEFAULT ''")
                cursor.execute("ALTER TABLE usuarios ADD COLUMN menus_permitidos TEXT DEFAULT ''")
            except Exception:
                pass

            cursor.execute("""
            CREATE TABLE IF NOT EXISTS produtos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                codigo_barras TEXT,
                codigo_produto TEXT UNIQUE,
                nome TEXT UNIQUE NOT NULL,
                unidade_padrao TEXT NOT NULL
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS fornecedores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                codigo_fornecedor TEXT UNIQUE,
                cnpj TEXT,
                nome TEXT UNIQUE NOT NULL
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS romaneios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                numero_romaneio TEXT UNIQUE NOT NULL,
                loja TEXT NOT NULL,
                loja_origem TEXT,
                loja_destino TEXT,
                data_recebimento TEXT NOT NULL,
                fornecedor TEXT,
                codigo_fornecedor TEXT,
                telefone_fornecedor TEXT,
                conferente TEXT NOT NULL,
                pagamento_a_vista TEXT NOT NULL,
                data_pagamento TEXT,
                caminho_foto TEXT,
                assinatura_conferente TEXT,
                assinatura_entregador TEXT,
                status_nota TEXT DEFAULT 'Pendente',
                tipo_operacao TEXT DEFAULT 'Compra',
                observacoes TEXT,
                foto_b64 TEXT,
                ass_conf_b64 TEXT,
                ass_ent_b64 TEXT
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS romaneio_itens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                romaneio_id INTEGER NOT NULL,
                produto TEXT NOT NULL,
                quantidade REAL NOT NULL,
                unidade TEXT NOT NULL,
                valor_unitario REAL,
                valor_total REAL,
                FOREIGN KEY (romaneio_id) REFERENCES romaneios (id)
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS bonificacoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                numero_nota TEXT NOT NULL,
                loja TEXT NOT NULL,
                data_entrada TEXT NOT NULL,
                valor_bonificacao REAL NOT NULL,
                status TEXT NOT NULL,
                produto_hortifruti TEXT NOT NULL,
                caminho_anexo TEXT,
                tipo_bonificacao TEXT DEFAULT 'Bonificação',
                anexo_b64 TEXT
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS baixas_avarias (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                loja_baixa TEXT NOT NULL,
                data_baixa TEXT NOT NULL,
                ref_bon_transferen TEXT NOT NULL,
                nf_baixa TEXT,
                nf_b_entrada TEXT NOT NULL,
                produto_hortifruti TEXT NOT NULL,
                quantidade_kg_cx REAL NOT NULL,
                valor_total_avaria REAL NOT NULL,
                saldo_restante_nota REAL NOT NULL,
                saldo_total_disponivel REAL NOT NULL,
                nf_baixa_b64 TEXT
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS troca_avarias (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                numero_controle TEXT UNIQUE NOT NULL,
                data_operacao TEXT NOT NULL,
                setor_loja TEXT NOT NULL,
                fornecedor TEXT NOT NULL,
                conferente TEXT NOT NULL,
                observacoes TEXT,
                assinatura_responsavel_b64 TEXT NOT NULL,
                assinatura_fornecedor_b64 TEXT NOT NULL,
                codigo_fornecedor TEXT,
                status TEXT DEFAULT 'Troca pendente',
                foto_operacao_b64 TEXT,
                criado_em TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """)
            cursor.execute("""
            CREATE TABLE IF NOT EXISTS troca_avarias_itens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                troca_id INTEGER NOT NULL,
                codigo_produto TEXT,
                descricao_produto TEXT NOT NULL,
                quantidade REAL NOT NULL,
                unidade TEXT NOT NULL,
                FOREIGN KEY (troca_id) REFERENCES troca_avarias(id) ON DELETE CASCADE
            )
            """)
            try:
                cursor.execute("ALTER TABLE bonificacoes ADD COLUMN anexo_b64 TEXT")
                cursor.execute("ALTER TABLE romaneios ADD COLUMN foto_b64 TEXT")
                cursor.execute("ALTER TABLE baixas_avarias ADD COLUMN nf_baixa_b64 TEXT")
            except Exception:
                pass

            for _sql_troca_mig in [
                "ALTER TABLE troca_avarias ADD COLUMN codigo_fornecedor TEXT",
                "ALTER TABLE troca_avarias ADD COLUMN status TEXT DEFAULT 'Troca pendente'",
                "ALTER TABLE troca_avarias ADD COLUMN foto_operacao_b64 TEXT",
                "ALTER TABLE troca_avarias ADD COLUMN numero_romaneio TEXT"
            ]:
                try:
                    cursor.execute(_sql_troca_mig)
                except Exception:
                    pass
            cursor.execute("UPDATE troca_avarias SET status = 'Troca realizada' WHERE status = 'Trocado'")
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS troca_avarias_historico (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    troca_id INTEGER NOT NULL,
                    status_anterior TEXT,
                    status_novo TEXT NOT NULL,
                    alterado_por TEXT NOT NULL,
                    data_hora TEXT DEFAULT CURRENT_TIMESTAMP,
                    observacao TEXT,
                    FOREIGN KEY (troca_id) REFERENCES troca_avarias(id) ON DELETE CASCADE
                )
            """)
            cursor.execute("SELECT * FROM usuarios WHERE login = '908'")
            usr_adm = cursor.fetchone()
            senha_hash_adm = gerar_hash_senha('0332')
            if not usr_adm:
                cursor.execute(
                    "INSERT INTO usuarios (nome, login, senha, perfil, tema_bg, notif_desktop) VALUES ('Administrador', '908', ?, 'Gestor', 'Logomarca Oficial Supernova', 0)",
                    (senha_hash_adm,)
                )
        _garantir_indices_bi(cursor)
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()
    return True

def manter_sessao_ativa_periodica():
    """Faz ping leve no banco sem espelhar tabelas durante a navegação."""
    agora_ts = time_module.time()
    ultimo_ping = st.session_state.get("ultimo_keep_alive_ts", 0.0)
    if agora_ts - ultimo_ping < 240:
        return

    st.session_state["ultimo_keep_alive_ts"] = agora_ts
    neon_url, _ = _obter_urls_postgres()
    if not neon_url:
        return

    conn = None
    try:
        # O endpoint ?ping=1 mantém o processo completo de sync/espelhamento.
        # Aqui basta manter o banco principal aquecido sem atrasar o usuário.
        conn = _conectar_pg_direto(neon_url, timeout=3, tentativas=1)
        cur = conn.cursor()
        cur.execute("SELECT 1")
        cur.fetchone()
    except Exception:
        pass
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

if not st.session_state.get("_schema_inicializado"):
    init_db()
    garantir_tabela_configuracoes_dispositivo()
    st.session_state["_schema_inicializado"] = True
manter_sessao_ativa_periodica()

if "usuario_logado" not in st.session_state:
    st.session_state["usuario_logado"] = None

def fazer_login(login_ou_nome, senha):
    conn, db_type = get_db_connection()
    try:
        cursor = conn.cursor()
        if db_type == "postgres":
            cursor.execute(
                "SELECT id, nome, perfil, login, senha, tema_bg, notif_desktop, custom_bg_b64, loja_atribuida, menus_permitidos FROM usuarios WHERE login = %s OR LOWER(nome) = LOWER(%s)",
                (login_ou_nome.strip(), login_ou_nome.strip()),
            )
        else:
            cursor.execute(
                "SELECT id, nome, perfil, login, senha, tema_bg, notif_desktop, custom_bg_b64, loja_atribuida, menus_permitidos FROM usuarios WHERE login = ? OR nome COLLATE NOCASE = ?",
                (login_ou_nome.strip(), login_ou_nome.strip()),
            )
        usr = cursor.fetchone()
        if usr:
            senha_banco = usr[4]
            if verificar_senha(senha, senha_banco):
                if senha_banco == senha:
                    hash_novo = gerar_hash_senha(senha)
                    cursor.execute(
                        "UPDATE usuarios SET senha = %s WHERE id = %s" if db_type == "postgres" else "UPDATE usuarios SET senha = ? WHERE id = ?",
                        (hash_novo, usr[0])
                    )
                    conn.commit()
                return (usr[0], usr[1], usr[2], usr[3], usr[5], usr[6], usr[7], usr[8], usr[9])
        return None
    finally:
        conn.close()

def _cnpj_filial_supernova(loja):
    """Retorna o CNPJ da filial a partir do nome ou código da loja."""
    loja_norm = re.sub(r"[^a-z0-9]+", " ", str(loja or "").lower()).strip()
    filiais = [
        (r"\b2868\b|\bloja\s*0?2\b|nova cidade", "34.551.382/0002-44"),
        (r"\b363\b|\bloja\s*0?3\b|terra nova", "34.551.382/0004-06"),
        (r"\b100\b|\bloja\s*0?4\b|manoa", "34.551.382/0003-25"),
        (r"\b842\b|\bloja\s*0?5\b|zumbi", "34.551.382/0005-97"),
        (r"\b3666\b|\bloja\s*0?6\b|oswaldo frota", "34.551.382/0006-78"),
        (r"\b4648\b|\bloja\s*0?7\b|mosaico", "34.551.382/0007-59"),
    ]
    for padrao, cnpj in filiais:
        if re.search(padrao, loja_norm):
            return cnpj
    return "34.551.382/0002-44"


def fmt_ptbr(val, decimais=2):
    try:
        f = float(val)
        s = f"{f:,.3f}" if decimais == 3 else f"{f:,.2f}"
        return s.replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return "0,00"

def gerar_pdf_romaneio(romaneio_data, itens_data):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
    story = []
    styles = getSampleStyleSheet()
    style_left = ParagraphStyle('Left', parent=styles['Normal'], alignment=0, fontName='Helvetica', fontSize=9)
    style_center = ParagraphStyle('Center', parent=styles['Normal'], alignment=1, fontName='Helvetica', fontSize=9)
    style_header_left = ParagraphStyle('HLeft', parent=styles['Normal'], alignment=0, fontName='Helvetica-Bold', fontSize=9, textColor=colors.whitesmoke)
    style_header_center = ParagraphStyle('HCenter', parent=styles['Normal'], alignment=1, fontName='Helvetica-Bold', fontSize=9, textColor=colors.whitesmoke)
    
    logo_path = buscar_caminho_logo()
    logo_img_header = RLImage(logo_path, width=70, height=50) if logo_path and os.path.exists(logo_path) else Paragraph("<b>SUPERNOVA<br/>CIDADE</b>", styles["Normal"])
    
    tipo_op_pdf = romaneio_data.get('tipo_operacao', 'Compra')
    cnpj_romaneio = _cnpj_filial_supernova(romaneio_data.get('loja') or romaneio_data.get('loja_origem'))
    header_table = Table([[logo_img_header, Paragraph(f"<b>SUPERMERCADO SUPERNOVA CIDADE</b><br/>CNPJ: {cnpj_romaneio}<br/>HortiControl - Romaneio de Recebimento ({tipo_op_pdf.upper()})", styles["Normal"]), Paragraph(f"<b>ROM:</b> {romaneio_data['numero_romaneio']}<br/><b>Data:</b> {romaneio_data['data_recebimento']}", styles["Normal"])]], colWidths=[80, 300, 160])
    header_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (0, 0), "CENTER"), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), colors.lightgrey)]))
    story.append(header_table)
    story.append(Spacer(1, 10))
    
    loja_txt_pdf = romaneio_data.get('loja', '')
    if tipo_op_pdf.lower() in ['transferência', 'transferência/bonificação']:
        loja_txt_pdf = f"Origem: {romaneio_data.get('loja_origem', '')} -> Destino: {romaneio_data.get('loja_destino', '')}"
    info_data = [
        [Paragraph(f"<b>Tipo de Operação:</b> {tipo_op_pdf}", styles["Normal"]), Paragraph(f"<b>Fornecedor:</b> {romaneio_data.get('fornecedor','')}", styles["Normal"])],
        [Paragraph(f"<b>Cód. Fornecedor:</b> {romaneio_data.get('codigo_fornecedor','')}", styles["Normal"]), Paragraph(f"<b>Telefone:</b> {romaneio_data.get('telefone_fornecedor','')}", styles["Normal"])],
        [Paragraph(f"<b>Loja / Rota:</b> {loja_txt_pdf}", styles["Normal"]), Paragraph(f"<b>Conferente:</b> {romaneio_data.get('conferente','')}", styles["Normal"])],
        [Paragraph(f"<b>Pagamento à Vista:</b> {romaneio_data.get('pagamento_a_vista','')}", styles["Normal"]), Paragraph(f"<b>Data Pagamento:</b> {romaneio_data.get('data_pagamento','')}" if romaneio_data.get("pagamento_a_vista") == "NÃO" else "", styles["Normal"])],
    ]
    info_table = Table(info_data, colWidths=[270, 270])
    info_table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BACKGROUND", (0, 0), (-1, -1), colors.whitesmoke)]))
    story.append(info_table)
    
    if romaneio_data.get('observacoes'):
        story.append(Spacer(1, 8))
        obs_table = Table([[Paragraph(f"<b>Informações Adicionais / Observações:</b><br/>{romaneio_data.get('observacoes')}", styles["Normal"])]], colWidths=[540])
        obs_table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), colors.whitesmoke), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
        story.append(obs_table)
        
    story.append(Spacer(1, 15))
    table_content = [[Paragraph("Item", style_header_center), Paragraph("Descrição do Produto", style_header_left), Paragraph("Qtd / Peso", style_header_center), Paragraph("UND", style_header_center), Paragraph("Vl. Unit", style_header_left), Paragraph("Total", style_header_left)]]
    total_geral = 0.0
    for idx, item in enumerate(itens_data, 1):
        v_unit = float(item[4]) if len(item) > 4 and item[4] is not None else 0.0
        v_tot = float(item[5]) if len(item) > 5 and item[5] is not None else 0.0
        qtd_val = float(item[2]) if len(item) > 2 and item[2] is not None else 0.0
        total_geral += v_tot
        table_content.append([Paragraph(str(idx), style_center), Paragraph(str(item[1]), style_left), Paragraph(fmt_ptbr(qtd_val, 3), style_center), Paragraph(str(item[3]), style_center), Paragraph(f"R$ {fmt_ptbr(v_unit, 2)}", style_left), Paragraph(f"R$ {fmt_ptbr(v_tot, 2)}", style_left)])
    itens_table = Table(table_content, colWidths=[35, 215, 75, 50, 75, 90])
    itens_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2D3748")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
    story.append(itens_table)
    story.append(Spacer(1, 8))
    
    total_table = Table([[f"TOTAL GERAL DO ROMANEIO: R$ {fmt_ptbr(total_geral, 2)}"]], colWidths=[540])
    total_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1A202C")), ("TEXTCOLOR", (0, 0), (-1, -1), colors.whitesmoke), ("ALIGN", (0, 0), (-1, -1), "RIGHT"), ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 10), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story.append(total_table)
    story.append(Spacer(1, 15))
    
    img_conf_pdf = None
    b64_conf = romaneio_data.get('ass_conf_b64', '')
    path_conf = romaneio_data.get('assinatura_conferente', '')
    
    if b64_conf:
        try:
            img_bytes = base64.b64decode(b64_conf)
            img_io = io.BytesIO(img_bytes)
            img_pil = Image.open(img_io).convert("RGBA")
            datas = list(img_pil.getdata())
            newData = []
            for item in datas:
                if item[0] > 180 and item[1] > 180 and item[2] > 180:
                    newData.append((255, 255, 255, 0))
                else:
                    newData.append(item)
            img_pil.putdata(newData)
            buf_clean = io.BytesIO()
            img_pil.save(buf_clean, format="PNG")
            buf_clean.seek(0)
            img_conf_pdf = RLImage(buf_clean, width=180, height=45)
        except Exception:
            pass
    elif path_conf and os.path.exists(path_conf):
        try:
            path_conf_transp = remover_fundo_branco(path_conf)
            img_conf_pdf = RLImage(path_conf_transp, width=180, height=45)
        except Exception:
            pass

    img_ent_pdf = None
    b64_ent = romaneio_data.get('ass_ent_b64', '')
    path_ent = romaneio_data.get('assinatura_entregador', '')
    
    if b64_ent:
        try:
            img_bytes_e = base64.b64decode(b64_ent)
            img_io_e = io.BytesIO(img_bytes_e)
            img_pil_e = Image.open(img_io_e).convert("RGBA")
            datas_e = list(img_pil_e.getdata())
            newData_e = []
            for item in datas_e:
                if item[0] > 180 and item[1] > 180 and item[2] > 180:
                    newData_e.append((255, 255, 255, 0))
                else:
                    newData_e.append(item)
            img_pil_e.putdata(newData_e)
            buf_clean_e = io.BytesIO()
            img_pil_e.save(buf_clean_e, format="PNG")
            buf_clean_e.seek(0)
            img_ent_pdf = RLImage(buf_clean_e, width=180, height=45)
        except Exception:
            pass
    elif path_ent and os.path.exists(path_ent):
        try:
            path_ent_transp = remover_fundo_branco(path_ent)
            img_ent_pdf = RLImage(path_ent_transp, width=180, height=45)
        except Exception:
            pass
        
    col_conf_cell = [img_conf_pdf if img_conf_pdf else Spacer(1, 45), Paragraph(f"<b>Assinatura do Conferente:</b><br/>{romaneio_data.get('conferente','')}", styles["Normal"])]
    col_ent_cell = [img_ent_pdf if img_ent_pdf else Spacer(1, 45), Paragraph(f"<b>Assinatura do Entregador / Fornecedor:</b><br/>{romaneio_data.get('fornecedor','')}", styles["Normal"])]
    ass_table = Table([[col_conf_cell, col_ent_cell]], colWidths=[270, 270])
    ass_table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("VALIGN", (0, 0), (-1, -1), "BOTTOM"), ("ALIGN", (0, 0), (-1, -1), "CENTER"), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story.append(ass_table)
    
    doc.build(story, onFirstPage=desenhar_fundo_pdf, onLaterPages=desenhar_fundo_pdf)
    buffer.seek(0)
    return buffer

def gerar_pdf_produtos(produtos_data):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
    story = []
    styles = getSampleStyleSheet()
    style_left = ParagraphStyle('Left', parent=styles['Normal'], alignment=0, fontName='Helvetica', fontSize=9)
    style_center = ParagraphStyle('Center', parent=styles['Normal'], alignment=1, fontName='Helvetica', fontSize=9)
    style_header_left = ParagraphStyle('HLeft', parent=styles['Normal'], alignment=0, fontName='Helvetica-Bold', fontSize=9, textColor=colors.whitesmoke)
    style_header_center = ParagraphStyle('HCenter', parent=styles['Normal'], alignment=1, fontName='Helvetica-Bold', fontSize=9, textColor=colors.whitesmoke)
    
    logo_path = buscar_caminho_logo()
    logo_img_header = RLImage(logo_path, width=70, height=50) if logo_path and os.path.exists(logo_path) else Paragraph("<b>SUPERNOVA<br/>CIDADE</b>", styles["Normal"])
    header_table = Table([[logo_img_header, Paragraph("<b>SUPERMERCADO SUPERNOVA CIDADE</b><br/>HortiControl - Relatório de Produtos Cadastrados", styles["Normal"]), Paragraph(f"<b>Data:</b> {datetime.now(ZoneInfo('America/Manaus')).strftime('%d/%m/%Y')}<br/><b>Total:</b> {len(produtos_data)}", styles["Normal"])]], colWidths=[80, 310, 150])
    header_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (0, 0), "CENTER"), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), colors.lightgrey)]))
    story.append(header_table)
    story.append(Spacer(1, 15))
    table_content = [[Paragraph("Item", style_header_center), Paragraph("Cód. Produto", style_header_center), Paragraph("Código de Barras", style_header_center), Paragraph("Nome do Produto", style_header_left), Paragraph("UND", style_header_center)]]
    for idx, p in enumerate(produtos_data, 1):
        table_content.append([Paragraph(str(idx), style_center), Paragraph(str(p[2] or "S/N"), style_center), Paragraph(str(p[1] or "S/N"), style_center), Paragraph(str(p[3]), style_left), Paragraph(str(p[4]), style_center)])
    prod_table = Table(table_content, colWidths=[35, 95, 125, 235, 50])
    prod_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2D3748")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
    story.append(prod_table)
    doc.build(story, onFirstPage=desenhar_fundo_pdf, onLaterPages=desenhar_fundo_pdf)
    buffer.seek(0)
    return buffer

def gerar_pdf_bonificacoes(df_bonf_data):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=letter, rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
    story = []
    styles = getSampleStyleSheet()
    style_left = ParagraphStyle('Left', parent=styles['Normal'], alignment=0, fontName='Helvetica', fontSize=8)
    style_center = ParagraphStyle('Center', parent=styles['Normal'], alignment=1, fontName='Helvetica', fontSize=8)
    style_header_left = ParagraphStyle('HLeft', parent=styles['Normal'], alignment=0, fontName='Helvetica-Bold', fontSize=8, textColor=colors.whitesmoke)
    style_header_center = ParagraphStyle('HCenter', parent=styles['Normal'], alignment=1, fontName='Helvetica-Bold', fontSize=8, textColor=colors.whitesmoke)
    
    logo_path = buscar_caminho_logo()
    logo_img_header = RLImage(logo_path, width=70, height=50) if logo_path and os.path.exists(logo_path) else Paragraph("<b>SUPERNOVA<br/>CIDADE</b>", styles["Normal"])
    header_table = Table([[logo_img_header, Paragraph("<b>SUPERMERCADO SUPERNOVA CIDADE</b><br/>HortiControl - Relatório de Controle de Bonificação", styles["Normal"]), Paragraph(f"<b>Data Emissão:</b> {datetime.now(ZoneInfo('America/Manaus')).strftime('%d/%m/%Y %H:%M')}<br/><b>Total Registros:</b> {len(df_bonf_data)}", styles["Normal"])]], colWidths=[80, 310, 150])
    header_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), colors.lightgrey)]))
    story.append(header_table)
    story.append(Spacer(1, 15))
    table_content = [[Paragraph("N° Nota", style_header_center), Paragraph("Tipo", style_header_center), Paragraph("Loja", style_header_center), Paragraph("Data Entrada", style_header_center), Paragraph("Valor (R$)", style_header_left), Paragraph("Status", style_header_center), Paragraph("Produto Hortifrúti", style_header_left)]]
    tot_val = 0.0
    for _, r in df_bonf_data.iterrows():
        v_b = float(r["valor_bonificacao"]) if r["valor_bonificacao"] else 0.0
        tot_val += v_b
        t_bonf = r.get("tipo_bonificacao", "Bonificação")
        table_content.append([Paragraph(str(r["numero_nota"]), style_center), Paragraph(str(t_bonf), style_center), Paragraph(str(r["loja"]), style_center), Paragraph(str(r["data_entrada"]), style_center), Paragraph(f"R$ {fmt_ptbr(v_b, 2)}", style_left), Paragraph(str(r["status"]), style_center), Paragraph(str(r["produto_hortifruti"]), style_left)])
    bonf_table = Table(table_content, colWidths=[55, 65, 65, 85, 70, 80, 120])
    bonf_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2D3748")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
    story.append(bonf_table)
    story.append(Spacer(1, 10))
    total_table = Table([[f"VALOR TOTAL BONIFICADO / TRANSFERIDO: R$ {fmt_ptbr(tot_val, 2)}"]], colWidths=[540])
    total_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1A202C")), ("TEXTCOLOR", (0, 0), (-1, -1), colors.whitesmoke), ("ALIGN", (0, 0), (-1, -1), "RIGHT"), ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story.append(total_table)
    doc.build(story, onFirstPage=desenhar_fundo_pdf, onLaterPages=desenhar_fundo_pdf)
    buffer.seek(0)
    return buffer

def gerar_pdf_baixas(df_baixas_data):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(letter), rightMargin=25, leftMargin=25, topMargin=25, bottomMargin=25)
    story = []
    styles = getSampleStyleSheet()
    style_left = ParagraphStyle('Left', parent=styles['Normal'], alignment=0, fontName='Helvetica', fontSize=8)
    style_center = ParagraphStyle('Center', parent=styles['Normal'], alignment=1, fontName='Helvetica', fontSize=8)
    style_header_left = ParagraphStyle('HLeft', parent=styles['Normal'], alignment=0, fontName='Helvetica-Bold', fontSize=8, textColor=colors.whitesmoke)
    style_header_center = ParagraphStyle('HCenter', parent=styles['Normal'], alignment=1, fontName='Helvetica-Bold', fontSize=8, textColor=colors.whitesmoke)
    
    logo_path = buscar_caminho_logo()
    logo_img_header = RLImage(logo_path, width=70, height=45) if logo_path and os.path.exists(logo_path) else Paragraph("<b>SUPERNOVA<br/>CIDADE</b>", styles["Normal"])
    header_table = Table([[logo_img_header, Paragraph("<b>SUPERMERCADO SUPERNOVA CIDADE</b><br/>HortiControl - Registro de Baixas de Avarias", styles["Normal"]), Paragraph(f"<b>Data Emissão:</b> {datetime.now(ZoneInfo('America/Manaus')).strftime('%d/%m/%Y %H:%M')}<br/><b>Total Registros:</b> {len(df_baixas_data)}", styles["Normal"])]], colWidths=[80, 520, 192])
    header_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), colors.lightgrey)]))
    story.append(header_table)
    story.append(Spacer(1, 12))
    table_content = [[
        Paragraph("LOJAS", style_header_center),
        Paragraph("Data Baixa", style_header_center),
        Paragraph("Ref. Bon. transferen", style_header_center),
        Paragraph("NF da baixa", style_header_center),
        Paragraph("NF de B. ENTRADA", style_header_center),
        Paragraph("Produto Hortifrúti", style_header_left),
        Paragraph("Qtd (kg/cx)", style_header_center),
        Paragraph("Valor Total Avaria (R$)", style_header_left),
        Paragraph("Saldo Original da NF", style_header_left),
        Paragraph("Saldo Total Utilizado", style_header_left),
        Paragraph("Saldo", style_header_left)
    ]]
    tot_val_avarias = 0.0
    for _, r in df_baixas_data.iterrows():
        v_av = float(r["valor_total_avaria"]) if r["valor_total_avaria"] else 0.0
        tot_val_avarias += v_av
        s_orig = r.get("saldo_original_nf")
        s_nota = r.get("saldo_restante_calculado", r["saldo_restante_nota"])
        s_util = float(r.get("saldo_total_utilizado", 0.0) or 0.0)
        txt_orig = f"R$ {fmt_ptbr(float(s_orig), 2)}" if pd.notna(s_orig) else "—"
        txt_saldo = f"R$ {fmt_ptbr(float(s_nota), 2)}" if pd.notna(s_nota) else "—"
        qtd_val = float(r["quantidade_kg_cx"]) if r["quantidade_kg_cx"] else 0.0
        table_content.append([
            Paragraph(str(r["loja_baixa"]), style_center),
            Paragraph(str(r["data_baixa"]), style_center),
            Paragraph(str(r["ref_bon_transferen"]), style_center),
            Paragraph(str(r["nf_baixa"] if r["nf_baixa"] else "S/Anexo"), style_center),
            Paragraph(str(r["nf_b_entrada"]), style_center),
            Paragraph(str(r["produto_hortifruti"]), style_left),
            Paragraph(fmt_ptbr(qtd_val, 3), style_center),
            Paragraph(f"R$ {fmt_ptbr(v_av, 2)}", style_left),
            Paragraph(txt_orig, style_left),
            Paragraph(f"R$ {fmt_ptbr(s_util, 2)}", style_left),
            Paragraph(txt_saldo, style_left),
        ])
    baixas_table = Table(table_content, colWidths=[58, 56, 66, 54, 62, 100, 46, 66, 66, 66, 66])
    baixas_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2D3748")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey)]))
    story.append(baixas_table)
    story.append(Spacer(1, 10))
    total_table = Table([[f"VALOR TOTAL DAS AVARIAS: R$ {fmt_ptbr(tot_val_avarias, 2)}"]], colWidths=[706])
    total_table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1A202C")), ("TEXTCOLOR", (0, 0), (-1, -1), colors.whitesmoke), ("ALIGN", (0, 0), (-1, -1), "RIGHT"), ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"), ("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story.append(total_table)
    doc.build(story, onFirstPage=desenhar_fundo_pdf, onLaterPages=desenhar_fundo_pdf)
    buffer.seek(0)
    return buffer

def gerar_pdf_relatorio_gerencial_bi(metrics_dict, df_bonf_sub, df_baixas_sub):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(letter), rightMargin=25, leftMargin=25, topMargin=25, bottomMargin=25)
    story = []
    styles = getSampleStyleSheet()
    style_left = ParagraphStyle('Left', parent=styles['Normal'], alignment=0, fontName='Helvetica', fontSize=8)
    style_center = ParagraphStyle('Center', parent=styles['Normal'], alignment=1, fontName='Helvetica', fontSize=8)
    style_header_center = ParagraphStyle('HCenter', parent=styles['Normal'], alignment=1, fontName='Helvetica-Bold', fontSize=8, textColor=colors.whitesmoke)
    
    logo_path = buscar_caminho_logo()
    logo_img = RLImage(logo_path, width=65, height=40) if logo_path and os.path.exists(logo_path) else Paragraph("<b>SUPERNOVA</b>", styles["Normal"])
    header = Table([[logo_img, Paragraph("<b>SUPERMERCADO SUPERNOVA CIDADE</b><br/>Relatório Gerencial de Bonificações, Transferências e Prevenção de Perdas (BI)", styles["Normal"]), Paragraph(f"<b>Emissão:</b> {datetime.now(ZoneInfo('America/Manaus')).strftime('%d/%m/%Y %H:%M')}", styles["Normal"])]], colWidths=[75, 530, 187])
    header.setStyle(TableStyle([("VALIGN", (0,0), (-1,-1), "MIDDLE"), ("GRID", (0,0), (-1,-1), 0.5, colors.grey), ("BACKGROUND", (0,0), (-1,-1), colors.lightgrey)]))
    story.append(header)
    story.append(Spacer(1, 10))
    kpi_summary = [
        [Paragraph("<b>Tot. Bonificado (R$)</b>", style_header_center), Paragraph("<b>Tot. Transferido (R$)</b>", style_header_center), Paragraph("<b>Avarias Bonificadas / Salvas (R$)</b>", style_header_center), Paragraph("<b>Taxa Cobertura (%)</b>", style_header_center), Paragraph("<b>Saldo Remanescente (R$)</b>", style_header_center)],
        [
            Paragraph(f"R$ {fmt_ptbr(metrics_dict['tot_bonf'], 2)}", style_center),
            Paragraph(f"R$ {fmt_ptbr(metrics_dict['tot_transf'], 2)}", style_center),
            Paragraph(f"R$ {fmt_ptbr(metrics_dict['tot_avaria'], 2)}", style_center),
            Paragraph(f"{fmt_ptbr(metrics_dict['taxa_cobertura'], 2)}%", style_center),
            Paragraph(f"R$ {fmt_ptbr(metrics_dict['saldo_restante'], 2)}", style_center),
        ]
    ]
    t_kpi = Table(kpi_summary, colWidths=[158, 158, 160, 158, 158])
    t_kpi.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#1A202C")), ("GRID", (0,0), (-1,-1), 0.5, colors.grey), ("VALIGN", (0,0), (-1,-1), "MIDDLE")]))
    story.append(t_kpi)
    story.append(Spacer(1, 12))
    story.append(Paragraph("<b>1. Resumo Analítico de Entradas e Bonificações Filtradas</b>", styles["Heading3"]))
    
    tb_b = [[Paragraph("N° Nota", style_header_center), Paragraph("Tipo", style_header_center), Paragraph("Loja", style_header_center), Paragraph("Data", style_header_center), Paragraph("Valor (R$)", style_header_center), Paragraph("Status", style_header_center), Paragraph("Produto", style_header_center)]]
    
    if not df_bonf_sub.empty:
        for _, r in df_bonf_sub.head(15).iterrows():
            num_nota_val = str(r["numero_nota"]) if "numero_nota" in r and pd.notna(r["numero_nota"]) else str(r.get("numero_romaneio", "N/A"))
            tipo_val = str(r.get("tipo_bonificacao", "Bonificação"))
            loja_val = str(r.get("loja", "N/A"))
            data_val = str(r.get("data_entrada", "N/A"))
            val_b_val = float(r["valor_bonificacao"]) if "valor_bonificacao" in r and pd.notna(r["valor_bonificacao"]) else 0.0
            status_val = str(r.get("status", "N/A"))
            prod_val = str(r.get("produto_hortifruti", "N/A"))

            tb_b.append([
                Paragraph(num_nota_val, style_center),
                Paragraph(tipo_val, style_center),
                Paragraph(loja_val, style_center),
                Paragraph(data_val, style_center),
                Paragraph(f"R$ {fmt_ptbr(val_b_val, 2)}", style_center),
                Paragraph(status_val, style_center),
                Paragraph(prod_val, style_left)
            ])
            
    table_b = Table(tb_b, colWidths=[65, 95, 95, 95, 80, 90, 272])
    table_b.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#2D3748")), ("GRID", (0,0), (-1,-1), 0.5, colors.grey), ("VALIGN", (0,0), (-1,-1), "MIDDLE")]))
    story.append(table_b)
    story.append(Spacer(1, 12))
    story.append(Paragraph("<b>2. Resumo de Baixas de Avarias Compensadas (Evitando Perdas Físicas e Financeiras)</b>", styles["Heading3"]))
    
    tb_bx = [[Paragraph("Loja", style_header_center), Paragraph("Data", style_header_center), Paragraph("Ref. Bon.", style_header_center), Paragraph("NF Ent.", style_header_center), Paragraph("Produto", style_header_center), Paragraph("Qtd (kg/cx)", style_header_center), Paragraph("Valor Avaria (R$)", style_header_center)]]
    
    if not df_baixas_sub.empty:
        for _, r in df_baixas_sub.head(15).iterrows():
            loja_bx_val = str(r.get("loja_baixa", "N/A"))
            data_bx_val = str(r.get("data_baixa", "N/A"))
            ref_bx_val = str(r.get("ref_bon_transferen", "N/A"))
            nf_ent_val = str(r.get("nf_b_entrada", "N/A"))
            prod_bx_val = str(r.get("produto_hortifruti", "N/A"))
            qtd_bx_val = float(r["quantidade_kg_cx"]) if "quantidade_kg_cx" in r and pd.notna(r["quantidade_kg_cx"]) else 0.0
            val_av_val = float(r["valor_total_avaria"]) if "valor_total_avaria" in r and pd.notna(r["valor_total_avaria"]) else 0.0

            tb_bx.append([
                Paragraph(loja_bx_val, style_center),
                Paragraph(data_bx_val, style_center),
                Paragraph(ref_bx_val, style_center),
                Paragraph(nf_ent_val, style_center),
                Paragraph(prod_bx_val, style_left),
                Paragraph(fmt_ptbr(qtd_bx_val, 3), style_center),
                Paragraph(f"R$ {fmt_ptbr(val_av_val, 2)}", style_left)
            ])
            
    table_bx = Table(tb_bx, colWidths=[90, 95, 90, 80, 237, 80, 120])
    table_bx.setStyle(TableStyle([("BACKGROUND", (0,0), (-1,0), colors.HexColor("#2D3748")), ("GRID", (0,0), (-1,-1), 0.5, colors.grey), ("VALIGN", (0,0), (-1,-1), "MIDDLE")]))
    story.append(table_bx)
    doc.build(story, onFirstPage=desenhar_fundo_pdf, onLaterPages=desenhar_fundo_pdf)
    buffer.seek(0)
    return buffer


# ==============================================================================
# MÓDULO CHATCONTROL - ASSISTENTE INTELIGENTE DE LOGÍSTICA & RELATÓRIOS
# ==============================================================================
LOJAS_MAP_CC = {
    "02": "Loja 02 - Nova Cidade",
    "nova cidade": "Loja 02 - Nova Cidade",
    "03": "Loja 03 - Terra Nova",
    "terra nova": "Loja 03 - Terra Nova",
    "04": "Loja 04 - Manoa",
    "manoa": "Loja 04 - Manoa",
    "05": "Loja 05 - Zumbi",
    "zumbi": "Loja 05 - Zumbi",
    "06": "Loja 06 - Oswaldo Frota",
    "oswaldo frota": "Loja 06 - Oswaldo Frota",
    "07": "Loja 07 - Mosaico",
    "mosaico": "Loja 07 - Mosaico",
}


def _cc_detectar_loja(texto_lower: str, lojas_disponiveis: list) -> str | None:
    for chave, padrao in LOJAS_MAP_CC.items():
        if re.search(rf"\b{re.escape(chave)}\b", texto_lower):
            for lj in lojas_disponiveis:
                if chave in lj.lower() or padrao.split("-")[-1].strip().lower() in lj.lower():
                    return lj
            return padrao
    for lj in lojas_disponiveis:
        if lj.lower() in texto_lower:
            return lj
    return None


def _cc_filtrar_periodo(df: pd.DataFrame, col_data: str, texto_lower: str) -> tuple[pd.DataFrame, str]:
    if df.empty or col_data not in df.columns:
        return df, "Todo o histórico"

    agora = datetime.now(ZoneInfo("America/Manaus"))
    datas = pd.to_datetime(df[col_data].astype(str).str.split(" ").str[0], format="%d/%m/%Y", errors="coerce")

    if "hoje" in texto_lower:
        return df[datas.dt.date == agora.date()], f"Hoje ({agora.strftime('%d/%m/%Y')})"
    if "ontem" in texto_lower:
        ontem = (agora - timedelta(days=1)).date()
        return df[datas.dt.date == ontem], f"Ontem ({ontem.strftime('%d/%m/%Y')})"
    if "7 dias" in texto_lower or "semana" in texto_lower:
        limite = (agora - timedelta(days=7)).replace(tzinfo=None)
        return df[datas >= limite], "Últimos 7 dias"
    if "30 dias" in texto_lower or "mês" in texto_lower or "mes" in texto_lower:
        limite = (agora - timedelta(days=30)).replace(tzinfo=None)
        return df[datas >= limite], "Últimos 30 dias"
    if "90 dias" in texto_lower or "trimestre" in texto_lower:
        limite = (agora - timedelta(days=90)).replace(tzinfo=None)
        return df[datas >= limite], "Últimos 90 dias"

    m_data = re.search(r"(\d{2}/\d{2}/\d{4})", texto_lower)
    if m_data:
        dt_alvo = pd.to_datetime(m_data.group(1), format="%d/%m/%Y", errors="coerce")
        if pd.notna(dt_alvo):
            return df[datas.dt.date == dt_alvo.date()], f"Data {m_data.group(1)}"

    return df, "Todo o histórico"


def _cc_gerar_excel_bytes(abas: dict) -> tuple[bytes, str, str]:
    try:
        import openpyxl  # noqa: F401
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            for nome_aba, df_aba in abas.items():
                nome_limpo = re.sub(r"[\\/*?:\[\]]", "_", nome_aba)[:31] or "Dados"
                df_export = df_aba.copy() if not df_aba.empty else pd.DataFrame({"Aviso": ["Sem registros no filtro"]})
                df_export.to_excel(writer, sheet_name=nome_limpo, index=False)
                ws = writer.sheets[nome_limpo]
                for col in ws.columns:
                    max_len = max(len(str(cell.value or "")) for cell in col)
                    ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 3, 12), 45)
        buffer.seek(0)
        return buffer.getvalue(), "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    except ImportError:
        primeiro_df = next(iter(abas.values())) if abas else pd.DataFrame()
        csv_bytes = primeiro_df.to_csv(index=False, sep=";").encode("utf-8-sig")
        return csv_bytes, "csv", "text/csv"


def _cc_gerar_pdf_dinamico(titulo_relatorio: str, subtitulo: str, df_dados: pd.DataFrame, resumo_rodape: str) -> bytes:
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(letter), rightMargin=25, leftMargin=25, topMargin=25, bottomMargin=25)
    story = []
    styles = getSampleStyleSheet()
    style_cell = ParagraphStyle("CCCell", parent=styles["Normal"], alignment=1, fontName="Helvetica", fontSize=8)
    style_head = ParagraphStyle("CCHead", parent=styles["Normal"], alignment=1, fontName="Helvetica-Bold", fontSize=8, textColor=colors.whitesmoke)

    logo_path = buscar_caminho_logo()
    logo_img = RLImage(logo_path, width=65, height=42) if logo_path and os.path.exists(logo_path) else Paragraph("<b>SUPERNOVA</b>", styles["Normal"])
    emissao = datetime.now(ZoneInfo("America/Manaus")).strftime("%d/%m/%Y %H:%M")

    header = Table(
        [[logo_img, Paragraph(f"<b>SUPERMERCADO SUPER NOVA CIDADE</b><br/>ChatControl • {titulo_relatorio}<br/><font size=8>{subtitulo}</font>", styles["Normal"]), Paragraph(f"<b>Emissão:</b> {emissao}<br/><b>Registros:</b> {len(df_dados)}", styles["Normal"])]],
        colWidths=[75, 535, 182],
    )
    header.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("GRID", (0, 0), (-1, -1), 0.5, colors.grey), ("BACKGROUND", (0, 0), (-1, -1), colors.lightgrey)]))
    story.append(header)
    story.append(Spacer(1, 12))

    if df_dados.empty:
        story.append(Paragraph("Nenhum registro encontrado para os filtros solicitados.", styles["Normal"]))
    else:
        df_pdf = df_dados.iloc[:, :9].head(150)
        col_w = 792.0 / max(len(df_pdf.columns), 1)
        tabela_rows = [[Paragraph(str(c), style_head) for c in df_pdf.columns]]
        for _, row in df_pdf.iterrows():
            tabela_rows.append([Paragraph(str(val if pd.notna(val) else "-"), style_cell) for val in row])

        tbl = Table(tabela_rows, colWidths=[col_w] * len(df_pdf.columns))
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B5E20")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F6F8")]),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        story.append(tbl)

    if resumo_rodape:
        story.append(Spacer(1, 10))
        foot = Table([[resumo_rodape]], colWidths=[792])
        foot.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1A202C")),
            ("TEXTCOLOR", (0, 0), (-1, -1), colors.whitesmoke),
            ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
            ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
        ]))
        story.append(foot)

    doc.build(story, onFirstPage=desenhar_fundo_pdf, onLaterPages=desenhar_fundo_pdf)
    buffer.seek(0)
    return buffer.getvalue()


def _cc_processar_comando(prompt: str) -> dict:
    texto = prompt.strip()
    texto_lower = texto.lower()
    ts_str = datetime.now(ZoneInfo("America/Manaus")).strftime("%Y%m%d_%H%M")

    conn, _ = get_db_connection()
    try:
        df_bonf = pd.read_sql_query("SELECT id, numero_nota, loja, data_entrada, valor_bonificacao, status, produto_hortifruti, tipo_bonificacao FROM bonificacoes ORDER BY id DESC", conn)
        df_baixas = pd.read_sql_query("SELECT id, loja_baixa, data_baixa, ref_bon_transferen, nf_baixa, nf_b_entrada, produto_hortifruti, quantidade_kg_cx, valor_total_avaria, saldo_restante_nota, saldo_total_disponivel FROM baixas_avarias ORDER BY id DESC", conn)
        df_rom = pd.read_sql_query("""
            SELECT r.id, r.numero_romaneio, r.loja, r.data_recebimento, r.fornecedor, r.conferente, r.tipo_operacao, r.status_nota,
                   COALESCE(SUM(i.valor_total), 0) AS valor_total_romaneio, COUNT(i.id) AS qtd_itens
            FROM romaneios r
            LEFT JOIN romaneio_itens i ON i.romaneio_id = r.id
            GROUP BY r.id, r.numero_romaneio, r.loja, r.data_recebimento, r.fornecedor, r.conferente, r.tipo_operacao, r.status_nota
            ORDER BY r.id DESC
        """, conn)
    finally:
        conn.close()

    lojas_existentes = sorted(list(
        set(df_bonf["loja"].dropna().astype(str))
        | set(df_baixas["loja_baixa"].dropna().astype(str))
        | set(df_rom["loja"].dropna().astype(str))
    ))
    loja_filtro = _cc_detectar_loja(texto_lower, lojas_existentes)

    # 1. BAIXAS DE AVARIAS
    if any(k in texto_lower for k in ["avaria", "avarias", "baixa", "baixas", "perda", "perdas"]):
        df_f = df_baixas.copy()
        if loja_filtro and not df_f.empty:
            df_f = df_f[df_f["loja_baixa"].str.lower() == loja_filtro.lower()]
        df_f, lbl_periodo = _cc_filtrar_periodo(df_f, "data_baixa", texto_lower)

        tot_avaria = float(df_f["valor_total_avaria"].sum()) if not df_f.empty else 0.0
        tot_qtd = float(df_f["quantidade_kg_cx"].sum()) if not df_f.empty else 0.0
        escopo = f"**{loja_filtro}**" if loja_filtro else "**Todas as Lojas**"

        resposta = (
            f"### 📉 Relatório de Baixas de Avarias\n"
            f"- **Escopo:** {escopo} | **Período:** {lbl_periodo}\n"
            f"- **Registros encontrados:** {len(df_f)}\n"
            f"- **Volume total baixado:** {fmt_ptbr(tot_qtd, 3)} kg/cx\n"
            f"- **Valor total compensado:** **R$ {fmt_ptbr(tot_avaria, 2)}**\n\n"
            f"Os arquivos em **PDF** e **Excel** estão prontos para download abaixo."
        )
        pdf_bytes = gerar_pdf_baixas(df_f).getvalue()
        plan_bytes, plan_ext, plan_mime = _cc_gerar_excel_bytes({"Baixas_Avarias": df_f})
        return {
            "role": "assistant",
            "content": resposta,
            "df_preview": df_f[["loja_baixa", "data_baixa", "nf_b_entrada", "produto_hortifruti", "quantidade_kg_cx", "valor_total_avaria"]].head(15) if not df_f.empty else None,
            "files": [
                {"label": "📥 Baixar PDF - Baixas de Avarias", "data": pdf_bytes, "file_name": f"ChatControl_Baixas_Avarias_{ts_str}.pdf", "mime": "application/pdf"},
                {"label": f"📊 Baixar Planilha (.{plan_ext})", "data": plan_bytes, "file_name": f"ChatControl_Baixas_Avarias_{ts_str}.{plan_ext}", "mime": plan_mime},
            ],
        }

    # 2. BONIFICAÇÕES E SALDOS
    if any(k in texto_lower for k in ["bonifica", "saldo", "nota", "transferência", "transferencia"]):
        df_f = df_bonf.copy()
        if loja_filtro and not df_f.empty:
            df_f = df_f[df_f["loja"].str.lower() == loja_filtro.lower()]
        if "disponível" in texto_lower or "disponivel" in texto_lower or "saldo" in texto_lower:
            df_f = df_f[df_f["status"].isin(["Disponível", "Parcialmente Utilizada"])]
        df_f, lbl_periodo = _cc_filtrar_periodo(df_f, "data_entrada", texto_lower)

        tot_bonf = float(df_f["valor_bonificacao"].sum()) if not df_f.empty else 0.0
        escopo = f"**{loja_filtro}**" if loja_filtro else "**Todas as Lojas**"

        resposta = (
            f"### 🎁 Controle de Bonificações\n"
            f"- **Escopo:** {escopo} | **Período:** {lbl_periodo}\n"
            f"- **Notas listadas:** {len(df_f)}\n"
            f"- **Valor total bonificado/transferido:** **R$ {fmt_ptbr(tot_bonf, 2)}**\n\n"
            f"Arquivos gerados e disponíveis abaixo."
        )
        pdf_bytes = gerar_pdf_bonificacoes(df_f).getvalue()
        plan_bytes, plan_ext, plan_mime = _cc_gerar_excel_bytes({"Bonificacoes": df_f})
        return {
            "role": "assistant",
            "content": resposta,
            "df_preview": df_f[["numero_nota", "tipo_bonificacao", "loja", "data_entrada", "valor_bonificacao", "status", "produto_hortifruti"]].head(15) if not df_f.empty else None,
            "files": [
                {"label": "📥 Baixar PDF - Bonificações", "data": pdf_bytes, "file_name": f"ChatControl_Bonificacoes_{ts_str}.pdf", "mime": "application/pdf"},
                {"label": f"📊 Baixar Planilha (.{plan_ext})", "data": plan_bytes, "file_name": f"ChatControl_Bonificacoes_{ts_str}.{plan_ext}", "mime": plan_mime},
            ],
        }

    # 3. ROMANEIOS DE RECEBIMENTO
    if any(k in texto_lower for k in ["romaneio", "romaneios", "recebimento", "fornecedor", "compra"]):
        df_f = df_rom.copy()
        if loja_filtro and not df_f.empty:
            df_f = df_f[df_f["loja"].str.lower() == loja_filtro.lower()]
        df_f, lbl_periodo = _cc_filtrar_periodo(df_f, "data_recebimento", texto_lower)

        tot_rom = float(df_f["valor_total_romaneio"].sum()) if not df_f.empty else 0.0
        escopo = f"**{loja_filtro}**" if loja_filtro else "**Todas as Lojas**"

        resposta = (
            f"### 📋 Relatório de Romaneios de Recebimento\n"
            f"- **Escopo:** {escopo} | **Período:** {lbl_periodo}\n"
            f"- **Total de romaneios:** {len(df_f)}\n"
            f"- **Valor financeiro total:** **R$ {fmt_ptbr(tot_rom, 2)}**\n\n"
            f"Baixe o consolidado em **PDF** ou **Excel** abaixo."
        )
        df_exibir = df_f[["numero_romaneio", "loja", "data_recebimento", "fornecedor", "conferente", "tipo_operacao", "qtd_itens", "valor_total_romaneio"]].copy()
        df_exibir.columns = ["Romaneio", "Loja", "Data", "Fornecedor", "Conferente", "Operação", "Itens", "Total (R$)"]
        pdf_bytes = _cc_gerar_pdf_dinamico(
            "Relatório Consolidado de Romaneios",
            f"Escopo: {loja_filtro or 'Todas as Lojas'} | Período: {lbl_periodo}",
            df_exibir,
            f"TOTAL GERAL DOS ROMANEIOS: R$ {fmt_ptbr(tot_rom, 2)}",
        )
        plan_bytes, plan_ext, plan_mime = _cc_gerar_excel_bytes({"Romaneios": df_exibir})
        return {
            "role": "assistant",
            "content": resposta,
            "df_preview": df_exibir.head(15) if not df_exibir.empty else None,
            "files": [
                {"label": "📥 Baixar PDF - Romaneios", "data": pdf_bytes, "file_name": f"ChatControl_Romaneios_{ts_str}.pdf", "mime": "application/pdf"},
                {"label": f"📊 Baixar Planilha (.{plan_ext})", "data": plan_bytes, "file_name": f"ChatControl_Romaneios_{ts_str}.{plan_ext}", "mime": plan_mime},
            ],
        }

    # 4. RESUMO EXECUTIVO GERAL / BI
    df_b_sub = df_bonf.copy()
    df_bx_sub = df_baixas.copy()
    if loja_filtro:
        if not df_b_sub.empty:
            df_b_sub = df_b_sub[df_b_sub["loja"].str.lower() == loja_filtro.lower()]
        if not df_bx_sub.empty:
            df_bx_sub = df_bx_sub[df_bx_sub["loja_baixa"].str.lower() == loja_filtro.lower()]

    df_b_sub, lbl_periodo = _cc_filtrar_periodo(df_b_sub, "data_entrada", texto_lower)
    df_bx_sub, _ = _cc_filtrar_periodo(df_bx_sub, "data_baixa", texto_lower)

    v_tot_bonf = float(df_b_sub[df_b_sub.get("tipo_bonificacao", "Bonificação") == "Bonificação"]["valor_bonificacao"].sum()) if not df_b_sub.empty else 0.0
    v_tot_transf = float(df_b_sub[df_b_sub.get("tipo_bonificacao", "Bonificação") == "Transferência de Bonificação"]["valor_bonificacao"].sum()) if not df_b_sub.empty else 0.0
    v_tot_entradas = float(df_b_sub["valor_bonificacao"].sum()) if not df_b_sub.empty else 0.0
    v_tot_avarias = float(df_bx_sub["valor_total_avaria"].sum()) if not df_bx_sub.empty else 0.0
    taxa_cobertura = float((v_tot_avarias / v_tot_entradas * 100)) if v_tot_entradas > 0 else 0.0
    saldo_restante = float(max(0.0, v_tot_entradas - v_tot_avarias))

    metrics_dict = {
        "tot_bonf": v_tot_bonf,
        "tot_transf": v_tot_transf,
        "tot_avaria": v_tot_avarias,
        "taxa_cobertura": taxa_cobertura,
        "saldo_restante": saldo_restante,
    }
    escopo = f"**{loja_filtro}**" if loja_filtro else "**Todas as Lojas (Rede Super Nova Cidade)**"
    resposta = (
        f"### 🏆 Resumo Executivo Gerencial — HortiControl\n"
        f"- **Escopo:** {escopo} | **Período:** {lbl_periodo}\n"
        f"- **1. Entradas Bonificadas:** R$ {fmt_ptbr(v_tot_bonf, 2)}\n"
        f"- **2. Transferências:** R$ {fmt_ptbr(v_tot_transf, 2)}\n"
        f"- **3. Perdas Evitadas (Avarias Cobertas):** **R$ {fmt_ptbr(v_tot_avarias, 2)}**\n"
        f"- **4. Taxa de Cobertura:** {fmt_ptbr(taxa_cobertura, 2)}%\n"
        f"- **5. Saldo Remanescente:** **R$ {fmt_ptbr(saldo_restante, 2)}**\n\n"
        f"O **PDF Executivo** e a **Planilha Completa (.xlsx)** estão prontos para download abaixo."
    )
    pdf_bi_bytes = gerar_pdf_relatorio_gerencial_bi(metrics_dict, df_b_sub, df_bx_sub).getvalue()
    plan_bi_bytes, plan_bi_ext, plan_bi_mime = _cc_gerar_excel_bytes({
        "Resumo_KPIs": pd.DataFrame([metrics_dict]),
        "Bonificacoes": df_b_sub,
        "Baixas_Avarias": df_bx_sub,
        "Romaneios": df_rom,
    })
    return {
        "role": "assistant",
        "content": resposta,
        "df_preview": None,
        "files": [
            {"label": "📥 Baixar PDF Executivo (BI)", "data": pdf_bi_bytes, "file_name": f"ChatControl_Relatorio_Executivo_{ts_str}.pdf", "mime": "application/pdf"},
            {"label": f"📊 Baixar Planilha Completa (.{plan_bi_ext})", "data": plan_bi_bytes, "file_name": f"ChatControl_Dados_Completos_{ts_str}.{plan_bi_ext}", "mime": plan_bi_mime},
        ],
    }


def _cc_buscar_mascote():
    for candidato in [
        "mascote_chatcontrol.png",
        "mascote_chatcontrol.png.png",
        "mascote_chatcontrol.jpg",
        "mascote_chatcontrol.jpeg",
    ]:
        if os.path.exists(candidato) and os.path.isfile(candidato):
            return candidato
    if os.path.exists("."):
        for arq in os.listdir("."):
            if arq.lower().startswith("mascote_chatcontrol") and os.path.isfile(arq):
                return arq
    return None


def _cc_mascote_b64():
    caminho = _cc_buscar_mascote()
    if not caminho:
        return "", "image/png"
    return obter_arquivo_b64_e_mime(caminho)


def render_chat_control():
    b64_m, mime_m = _cc_mascote_b64()
    mascote_path = _cc_buscar_mascote()
    avatar_cc = mascote_path if mascote_path else "🍏"

    if b64_m:
        st.markdown(
            f"""
            <div style="display:flex; align-items:center; gap:14px; margin-bottom:8px;">
                <img src="data:{mime_m};base64,{b64_m}"
                     style="width:58px; height:58px; border-radius:50%; object-fit:cover;
                            border:2px solid #4CAF50; box-shadow:0 4px 12px rgba(0,0,0,0.45);" />
                <div>
                    <h3 style="margin:0; padding:0;">ChatControl — Assistente Inteligente de Logística</h3>
                    <span style="font-size:13px; opacity:0.85;">
                        Solicite relatórios gerenciais, saldos de bonificação, baixas de avarias ou romaneios por loja e período.
                    </span>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.markdown("### 🍏 ChatControl — Assistente Inteligente de Logística")
        st.caption("Solicite relatórios gerenciais, saldos de bonificação, baixas de avarias ou romaneios por loja e período.")

    if "chatcontrol_mensagens" not in st.session_state:
        st.session_state["chatcontrol_mensagens"] = [
            {
                "role": "assistant",
                "content": (
                    "Olá! Sou o **ChatControl** do HortiControl. Posso consultar o banco de dados em tempo real e gerar relatórios prontos para download em **PDF** e **Excel**.\n\n"
                    "**Exemplos do que você pode pedir:**\n"
                    "- *\"Gerar relatório executivo geral\"*\n"
                    "- *\"Relatório de baixas de avarias da Loja 04 Manoa nos últimos 30 dias\"*\n"
                    "- *\"Mostrar saldo disponível de bonificações\"*\n"
                    "- *\"Romaneios recebidos hoje\"*"
                ),
                "df_preview": None,
                "files": [],
            }
        ]

    col_at1, col_at2, col_at3, col_at4 = st.columns(4)
    atalho_prompt = None
    if col_at1.button("📊 Resumo Executivo", use_container_width=True, key="cc_btn_exec"):
        atalho_prompt = "Gerar relatório executivo geral"
    if col_at2.button("🎁 Saldos Bonificação", use_container_width=True, key="cc_btn_bonf"):
        atalho_prompt = "Mostrar saldo disponível de bonificações"
    if col_at3.button("📉 Baixas de Avarias", use_container_width=True, key="cc_btn_avaria"):
        atalho_prompt = "Relatório de baixas de avarias"
    if col_at4.button("🗑️ Limpar Chat", use_container_width=True, key="cc_btn_limpar"):
        st.session_state["chatcontrol_mensagens"] = st.session_state["chatcontrol_mensagens"][:1]
        st.rerun()

    st.markdown("---")

    box_msgs = st.container(height=360)
    with box_msgs:
        for idx_msg, msg in enumerate(st.session_state["chatcontrol_mensagens"]):
            av = avatar_cc if msg["role"] == "assistant" else None
            with st.chat_message(msg["role"], avatar=av):
                st.markdown(msg["content"])
                if msg.get("df_preview") is not None and not msg["df_preview"].empty:
                    st.dataframe(msg["df_preview"], use_container_width=True, hide_index=True)
                arquivos = msg.get("files") or []
                if arquivos:
                    cols_dl = st.columns(len(arquivos))
                    for idx_f, arq in enumerate(arquivos):
                        with cols_dl[idx_f]:
                            st.download_button(
                                label=arq["label"],
                                data=arq["data"],
                                file_name=arq["file_name"],
                                mime=arq["mime"],
                                type="primary" if idx_f == 0 else "secondary",
                                key=f"cc_dl_{idx_msg}_{idx_f}",
                                use_container_width=True,
                            )

    prompt_usuario = st.chat_input("Digite sua solicitação para o ChatControl (ex: Relatório de avarias Loja 02)...")
    comando_final = atalho_prompt or prompt_usuario

    if comando_final:
        st.session_state["chatcontrol_mensagens"].append({
            "role": "user",
            "content": comando_final,
            "df_preview": None,
            "files": [],
        })
        with st.spinner("ChatControl consultando dados e gerando arquivos..."):
            resposta_bot = _cc_processar_comando(comando_final)
        st.session_state["chatcontrol_mensagens"].append(resposta_bot)
        st.rerun()


@st.dialog("🍏 ChatControl — Assistente Inteligente de Logística", width="large")
def _abrir_modal_chatcontrol():
    render_chat_control()


def render_widget_flutuante_chatcontrol():
    """Renderiza o botão flutuante discreto do ChatControl acima da barra inferior."""
    b64_m, mime_m = _cc_mascote_b64()
    icone_url = f"data:{mime_m};base64,{b64_m}" if b64_m else ""

    if icone_url:
        st.markdown(
            f"""
            <style>
            div.st-key-btn_flutuante_chatcontrol {{
                position: fixed !important;
                bottom: 84px !important;
                right: 20px !important;
                left: auto !important;
                z-index: 2147483647 !important;
                width: auto !important;
            }}
            div.st-key-btn_flutuante_chatcontrol button {{
                display: flex !important;
                align-items: center !important;
                justify-content: center !important;
                width: 60px !important;
                height: 60px !important;
                min-height: 60px !important;
                padding: 0 !important;
                border-radius: 50% !important;
                border: 2px solid #4CAF50 !important;
                background-color: #0E140C !important;
                background-image: url("{icone_url}") !important;
                background-size: cover !important;
                background-repeat: no-repeat !important;
                background-position: center !important;
                box-shadow: 0 6px 18px rgba(0, 0, 0, 0.7) !important;
                transition: transform 0.2s ease !important;
                overflow: hidden !important;
                position: relative !important;
                z-index: 2147483647 !important;
            }}
            div.st-key-btn_flutuante_chatcontrol button:hover {{
                transform: scale(1.07) !important;
            }}
            div.st-key-btn_flutuante_chatcontrol button::before,
            div.st-key-btn_flutuante_chatcontrol button::after,
            div.st-key-btn_flutuante_chatcontrol::before,
            div.st-key-btn_flutuante_chatcontrol::after {{
                display: none !important;
                content: none !important;
            }}
            div.st-key-btn_flutuante_chatcontrol button p,
            div.st-key-btn_flutuante_chatcontrol button span {{
                display: none !important;
                font-size: 0 !important;
                color: transparent !important;
                background: transparent !important;
            }}
            </style>
            """,
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            """
            <style>
            div.st-key-btn_flutuante_chatcontrol {
                position: fixed !important;
                bottom: 84px !important;
                right: 20px !important;
                left: auto !important;
                z-index: 2147483647 !important;
                width: auto !important;
            }
            div.st-key-btn_flutuante_chatcontrol button {
                border-radius: 50% !important;
                width: 56px !important;
                height: 56px !important;
                min-height: 56px !important;
                padding: 0 !important;
                border: 2px solid #4CAF50 !important;
                background-color: #1B5E20 !important;
                color: #FFFFFF !important;
                font-weight: 700 !important;
                box-shadow: 0 6px 18px rgba(0, 0, 0, 0.7) !important;
                position: relative !important;
                z-index: 2147483647 !important;
            }
            </style>
            """,
            unsafe_allow_html=True,
        )

    if st.button("CC", key="btn_flutuante_chatcontrol", help="Abrir ChatControl"):
        _abrir_modal_chatcontrol()


def obter_css_fundo(tema_selecionado, custom_b64=""):
    if tema_selecionado == "Fundo Branco":
        return """
        <style>
        .stApp, [data-testid="stAppViewContainer"] {
            background-color: #FFFFFF !important;
            color: #111827 !important;
        }
        .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp span, .stApp label, .stApp li {
            color: #111827 !important;
        }
        </style>
        """
    elif tema_selecionado == "Verde Supernova (Escuro)":
        return """
        <style>
        .stApp, [data-testid="stAppViewContainer"] {
            background-color: #0E140C !important;
            color: #F8FAFC !important;
        }
        .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp span, .stApp label, .stApp li {
            color: #F8FAFC !important;
        }
        </style>
        """
    elif tema_selecionado == "Azul Corporativo Executivo":
        return """
        <style>
        .stApp, [data-testid="stAppViewContainer"] {
            background-color: #0A192F !important;
            color: #F8FAFC !important;
        }
        .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp span, .stApp label, .stApp li {
            color: #F8FAFC !important;
        }
        </style>
        """
    elif tema_selecionado == "Grafite High-Tech":
        return """
        <style>
        .stApp, [data-testid="stAppViewContainer"] {
            background-color: #181A1B !important;
            color: #F8FAFC !important;
        }
        .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp span, .stApp label, .stApp li {
            color: #F8FAFC !important;
        }
        </style>
        """
    elif custom_b64:
        return f"""
        <style>
        .stApp, [data-testid="stAppViewContainer"] {{
            background-image: linear-gradient(rgba(0,0,0,0.72), rgba(0,0,0,0.72)), url("data:image/jpeg;base64,{custom_b64}");
            background-size: cover;
            background-position: center;
            background-attachment: fixed;
            color: #F8FAFC !important;
        }}
        .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp span, .stApp label, .stApp li {{
            color: #F8FAFC !important;
        }}
        </style>
        """
    return """
    <style>
    .stApp h1, .stApp h2, .stApp h3, .stApp h4, .stApp p, .stApp span, .stApp label, .stApp li {
        color: #F8FAFC !important;
    }
    </style>
    """

@st.cache_resource(show_spinner=False, max_entries=8)
def _ler_imagem_fundo_b64_cached(caminho_imagem, mtime_ns, tamanho_bytes):
    """Reaproveita a imagem padrão já codificada entre os reruns do Streamlit."""
    try:
        with open(caminho_imagem, "rb") as arquivo_fundo:
            return base64.b64encode(arquivo_fundo.read()).decode("utf-8")
    except Exception:
        return ""


img_padrao_fundo = None
arquivos_raiz = os.listdir(".") if os.path.exists(".") else []
candidatos_prioritarios = [
    "tela de login padrao.jpeg",
    "tela de login padrao.jpg",
    "tela de login padrao.png",
    "tela de login padrao.jpeg.jpeg",
    "tela_de_login_padrao.jpeg",
    "tela_de_login_padrao.jpg",
    "tela_de_login_padrao.png",
]
for cand in candidatos_prioritarios:
    for arq in arquivos_raiz:
        if arq.lower() == cand.lower():
            img_padrao_fundo = arq
            break
    if img_padrao_fundo:
        break

if not img_padrao_fundo:
    for arq in arquivos_raiz:
        if "tela de login padrao" in arq.lower() or "tela_de_login_padrao" in arq.lower():
            img_padrao_fundo = arq
            break

b64_padrao_global = ""
if img_padrao_fundo:
    try:
        _meta_fundo = os.stat(img_padrao_fundo)
        b64_padrao_global = _ler_imagem_fundo_b64_cached(
            img_padrao_fundo,
            int(_meta_fundo.st_mtime_ns),
            int(_meta_fundo.st_size),
        )
    except Exception:
        pass

# ---------------------------------------------------------
# TELA DE LOGIN
# ---------------------------------------------------------
if "usuario_logado" not in st.session_state:
    st.session_state["usuario_logado"] = None

if st.session_state["usuario_logado"] is None:
    instalar_navegacao_enter_campos()
    tema_login_padrao = st.session_state.get("tema_bg_selecionado", "Logomarca Oficial Supernova")
    b64_login_padrao = st.session_state.get("custom_bg_b64", b64_padrao_global)
    css_login = obter_css_fundo(tema_login_padrao, b64_login_padrao)
    if css_login:
        st.markdown(css_login, unsafe_allow_html=True)

    logo_display = buscar_caminho_icone_app()
    if not logo_display:
        for nome in ["logo_romaneio.png.jpg", "logo_romaneio.png", "logo.png", "tela de login padrao.jpeg", "Tela de login.jpeg.jpeg"]:
            if os.path.exists(nome):
                logo_display = nome
                break
            
    if logo_display:
        logo_b64_transp = obter_logo_transparente_b64(logo_display)
        if logo_b64_transp:
            st.markdown(
                f"""
                <div style="width: 100%; display: flex; justify-content: center; align-items: center; margin: 4px auto 18px auto; padding: 0; text-align: center;">
                    <img src="data:image/png;base64,{logo_b64_transp}" 
                         style="display: block; margin: 0 auto; max-height: 200px; max-width: 72vw; width: auto; height: auto;
                                filter: drop-shadow(0px 12px 22px rgba(0,0,0,0.85)) 
                                        drop-shadow(0px 4px 10px rgba(0,200,0,0.35));" />
                </div>
                """,
                unsafe_allow_html=True
            )
        else:
            b64_raw_lg, mime_raw_lg = obter_arquivo_b64_e_mime(logo_display)
            if b64_raw_lg:
                st.markdown(
                    f"""
                    <div style="width: 100%; display: flex; justify-content: center; align-items: center; margin: 4px auto 18px auto;">
                        <img src="data:{mime_raw_lg};base64,{b64_raw_lg}"
                             style="display: block; margin: 0 auto; width: 190px; max-width: 70vw; border-radius: 28px;" />
                    </div>
                    """,
                    unsafe_allow_html=True
                )

    col_vazia_esq, col_central, col_vazia_dir = st.columns([0.1, 3.8, 0.1])
    with col_central:
                
        st.markdown("<h2 style='text-align: center; color: white;'>HortiControl - Sistema de Recebimento Hortifrúti</h2>", unsafe_allow_html=True)
            
        with st.form("form_login", enter_to_submit=False):
            login_input = st.text_input("Usuário / Login ou Nome Completo", value="", placeholder="")
            senha_input = st.text_input("Senha", type="password", value="", placeholder="")
            loja_login_sel = st.selectbox(
                "Selecione a Loja de Atuação",
                ["", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"],
                index=0
            )
            btn_entrar = st.form_submit_button("Entrar no Sistema", type="primary")
            if btn_entrar:
                if not loja_login_sel:
                    st.error("Por favor, selecione a loja em que você está atuando antes de entrar.")
                else:
                    with spinner_supernova("Validando acesso no Supernova..."):
                        usuario = fazer_login(login_input, senha_input)
                        if usuario and str(usuario[2]).strip().lower() == "conferente" and not str(usuario[7] or "").strip():
                            st.error("Este conferente ainda não possui uma loja de atuação cadastrada. Solicite ao administrador que atualize seu cadastro.")
                        elif usuario and str(usuario[2]).strip().lower() == "conferente" and str(usuario[7]).strip().upper() != loja_login_sel.strip().upper():
                            st.error(f"Acesso bloqueado: este usuário está vinculado à {usuario[7]}. Se foi transferido, solicite a atualização do cadastro.")
                        elif usuario:
                            st.session_state["usuario_logado"] = {
                                "id": usuario[0],
                                "nome": usuario[1],
                                "perfil": usuario[2],
                                "login": usuario[3],
                                "loja_atual": loja_login_sel,
                                "menus_permitidos": json.loads(usuario[8]) if usuario[8] else []
                            }
                            tema_usr_db = usuario[4] if usuario[4] else "Logomarca Oficial Supernova"
                            st.session_state["tema_bg_selecionado"] = tema_usr_db
                            st.session_state["notif_desktop_toggle"] = bool(usuario[5]) if usuario[5] is not None else False
                            
                            if usuario[6]:
                                st.session_state["custom_bg_b64"] = usuario[6]
                            elif tema_usr_db == "Logomarca Oficial Supernova":
                                st.session_state["custom_bg_b64"] = b64_padrao_global

                            st.success(f"Bem-vindo(a), {usuario[1]} na {loja_login_sel}!")
                            st.rerun()
                        else:
                            st.error("Usuário ou senha incorretos.")
else:
    instalar_navegacao_enter_campos()
    user_info = st.session_state["usuario_logado"]
    perfil_db = str(user_info.get("perfil", "")).strip().lower()
    
    # Apenas o administrador/gestor pode alterar as preferências deste aparelho.
    is_admin = (str(user_info.get("login", "")).lower() == "908" or "gestor" in perfil_db or "adm" in perfil_db or "assistente" in perfil_db)
    is_auxiliar = ("auxiliar" in perfil_db)
    is_conferente = ("conferente" in perfil_db and not is_admin and not is_auxiliar)

    # Preferências são carregadas pelo ID do navegador, não pelo usuário logado.
    # Assim, após o administrador salvar e sair, o conferente verá o mesmo padrão.
    try:
        _prefs_device = carregar_configuracoes_dispositivo(_device_id)
    except Exception as _prefs_error:
        print(f"CONFIG DISPOSITIVO: não foi possível carregar preferências: {_prefs_error}")
        _prefs_device = {"fonte_cor": "#F8FAFC", "fonte_tamanho": 16}
    st.session_state["_fonte_cor_dispositivo"] = _prefs_device["fonte_cor"]
    st.session_state["_fonte_tamanho_dispositivo"] = _prefs_device["fonte_tamanho"]
    loja_atual_usuario = user_info.get("loja_atual", "Não definida")

    tema_selecionado_usuario = st.session_state.get("tema_bg_selecionado", "Logomarca Oficial Supernova")
    custom_bg_b64_usuario = st.session_state.get("custom_bg_b64", b64_padrao_global)
    
    if tema_selecionado_usuario == "Logomarca Oficial Supernova" and not custom_bg_b64_usuario:
        custom_bg_b64_usuario = b64_padrao_global
        st.session_state["custom_bg_b64"] = custom_bg_b64_usuario

    css_fundo_dinamico = obter_css_fundo(tema_selecionado_usuario, custom_bg_b64_usuario)
    if css_fundo_dinamico:
        st.markdown(css_fundo_dinamico, unsafe_allow_html=True)

    # Aplicar depois do tema para que a preferência do administrador prevaleça.
    st.markdown(f"""<style>
    .stApp, .stApp p, .stApp label, .stApp span, .stApp li,
    .stApp div[data-testid="stMarkdownContainer"],
    .stApp input, .stApp textarea, .stApp select,
    .stApp [data-testid="stMetricValue"] {{
        color: {_prefs_device['fonte_cor']} !important;
        font-size: {_prefs_device['fonte_tamanho']}px !important;
    }}
    </style>""", unsafe_allow_html=True)

    st.markdown("---")
    tipo_perfil_txt = f"👤 {user_info.get('perfil', 'Usuário')} ({loja_atual_usuario})"
    modo_bd_atual = st.session_state.get("_banco_ativo_modo", "Neon (Principal)")
    cor_bd_badge = "#2e7d32" if "Principal" in modo_bd_atual else "#ed6c02"
    st.markdown(
        f"**Usuário:** {user_info['nome']} &nbsp;|&nbsp; **Perfil:** {tipo_perfil_txt} &nbsp;|&nbsp; "
        f"<span style='background:{cor_bd_badge};color:#fff;padding:2px 8px;border-radius:10px;font-size:13px;'>🗄️ {modo_bd_atual}</span>",
        unsafe_allow_html=True,
    )
    if _ESTADO_DADOS["desatualizado"]:
        st.warning("📡 Sem conexão com o banco no momento: exibindo os dados da última leitura. Salvar novos registros pode falhar até a conexão voltar.")
    if _FILA_CHAT["itens"]:
        st.info(f"✉️ {len(_FILA_CHAT['itens'])} notificação(ões) do Google Chat aguardando reenvio automático.")
    qtd_sync_recente = st.session_state.pop("_qtd_ultima_sincronizacao", 0)
    if qtd_sync_recente > 0:
        st.success(f"🔄 {qtd_sync_recente} registro(s) salvos na contingência (Supabase) foram sincronizados automaticamente para o Neon!")

    _colunas_topo = st.columns([1.2, 1.2, 1.0] if is_admin else [1.2, 1.0], vertical_alignment="center")
    with _colunas_topo[0]:
        if st.button("🔄 Atualizar aplicativo", type="secondary", key="btn_atualizar_app_topo", use_container_width=True, help="Limpar caches, sincronizar e recarregar os dados"):
            with spinner_supernova("Atualizando aplicativo e dados..."):
                try:
                    st.cache_data.clear()
                except Exception:
                    for _cache_fn in (carregar_produtos_cached, carregar_fornecedores_cached):
                        try:
                            _cache_fn.clear()
                        except Exception:
                            pass
                try:
                    tentar_reconciliacao_automatica(forcar=True)
                except Exception as _refresh_error:
                    print(f"ATUALIZAR APP: falha na sincronização: {_refresh_error}")
            st.rerun()
    if is_admin:
        with _colunas_topo[1]:
            if st.button("⚙️ Configurações", type="primary", key="btn_abrir_config_topo", use_container_width=True):
                st.session_state["exibir_modal_config"] = not st.session_state.get("exibir_modal_config", False)
    with _colunas_topo[-1]:
        if st.button("🚪 Sair", type="secondary", key="btn_sair_sistema_principal", use_container_width=True):
            st.session_state["usuario_logado"] = None
            st.session_state["exibir_modal_config"] = False
            st.rerun()

    if is_admin and st.session_state.get("exibir_modal_config", False):
        with st.expander("⚙️ Configurações do Aplicativo & Planos de Fundo Múltiplos", expanded=True):
            st.markdown("### 🔤 Aparência das fontes deste aparelho")
            st.caption("Estas preferências ficam salvas neste navegador/aparelho. O administrador configura uma vez; depois o conferente pode entrar com o próprio usuário.")
            _prefs_atuais = carregar_configuracoes_dispositivo(_device_id)
            cfg_cor_fonte = st.color_picker("Cor das fontes", value=_prefs_atuais["fonte_cor"], key="cfg_cor_fonte_device")
            cfg_tamanho_fonte = st.slider("Tamanho das fontes", min_value=12, max_value=24, value=int(_prefs_atuais["fonte_tamanho"]), step=1, key="cfg_tamanho_fonte_device")
            if st.button("💾 Salvar aparência neste aparelho", type="primary", key="btn_salvar_aparencia_device"):
                try:
                    salvar_configuracoes_dispositivo(_device_id, cfg_cor_fonte, cfg_tamanho_fonte)
                    st.success("Aparência salva neste aparelho. Ela continuará ativa após sair do administrador e entrar com o usuário do conferente.")
                    st.rerun()
                except Exception as _save_style_error:
                    st.error(f"Não foi possível salvar a aparência: {_save_style_error}")

            st.markdown("---")
            st.markdown("### 📁 Conectar a pasta de fotos do Google Drive")
            st.caption("Autorize somente a pasta Fotos Romaneio e Troca. No seletor, escolha essa pasta para permitir que o HortiControl crie anexos nela.")
            try:
                _drive_cfg_config = st.secrets.get("google_drive", {})
            except Exception:
                _drive_cfg_config = {}
            if st.button("🔐 Autorizar pasta Fotos Romaneio e Troca", key="btn_authorizar_pasta_google_drive"):
                _api_key_picker_drive = str(_drive_cfg_config.get("api_key", "")).strip()
                _project_number_picker_drive = str(_drive_cfg_config.get("project_number", "")).strip()
                _folder_id_config_drive = str(_drive_cfg_config.get("folder_id", "")).strip()
                if not _api_key_picker_drive:
                    st.error("Configure a chave da Google Picker API em [google_drive].api_key nos Secrets do Streamlit.")
                elif not _project_number_picker_drive:
                    st.error("Configure o número do projeto em [google_drive].project_number nos Secrets do Streamlit.")
                elif not _folder_id_config_drive:
                    st.error("Configure o ID da pasta em [google_drive].folder_id nos Secrets do Streamlit.")
                else:
                    _token_picker_drive, _erro_token_picker_drive = obter_token_google_drive_picker()
                    if not _token_picker_drive:
                        st.error(_erro_token_picker_drive or "Não foi possível autorizar o Google Drive.")
                    else:
                        _picker_html_drive = f"""
                        <div style="font-family:Arial,sans-serif;padding:8px;color:#222">
                          <p>Selecione a pasta <b>Fotos Romaneio e Troca</b> para confirmar o acesso do HortiControl.</p>
                          <button id="openPickerDrive" style="padding:10px 16px;background:#1a73e8;color:white;border:0;border-radius:6px;cursor:pointer">Abrir seletor do Google Drive</button>
                          <p id="pickerStatusDrive" style="margin-top:12px"></p>
                        </div>
                        <script src="https://apis.google.com/js/api.js"></script>
                        <script>
                          const pickerAccessTokenDrive = {json.dumps(_token_picker_drive)};
                          const pickerApiKeyDrive = {json.dumps(_api_key_picker_drive)};
                          const expectedFolderIdDrive = {json.dumps(_folder_id_config_drive)};
                          const pickerProjectNumberDrive = {json.dumps(_project_number_picker_drive)};
                          const pickerOriginDrive = "https://romaneio-hortifruti-zjkdmo2px3hcxfy66tpogu.streamlit.app";
                          function pickerCallbackDrive(data) {{
                            if (data.action === google.picker.Action.PICKED && data.docs && data.docs.length) {{
                              const folder = data.docs[0];
                              const status = document.getElementById("pickerStatusDrive");
                              if (folder.id === expectedFolderIdDrive) {{
                                status.textContent = "Pasta correta autorizada: " + (folder.name || "Fotos Romaneio e Troca") + ".";
                              }} else {{
                                status.textContent = "A pasta escolhida não corresponde à pasta configurada. Selecione Fotos Romaneio e Troca.";
                              }}
                            }}
                          }}
                          document.getElementById("openPickerDrive").addEventListener("click", function() {{
                            gapi.load("picker", {{callback: function() {{
                              const view = new google.picker.DocsView(google.picker.ViewId.FOLDERS);
                              // Com o escopo drive.file, use lista em vez de miniaturas.
                              view.setMode(google.picker.DocsViewMode.LIST);
                              view.setIncludeFolders(true);
                              view.setSelectFolderEnabled(true);
                              view.setMimeTypes("application/vnd.google-apps.folder");
                              const picker = new google.picker.PickerBuilder()
                                .addView(view)
                                .setOAuthToken(pickerAccessTokenDrive)
                                .setDeveloperKey(pickerApiKeyDrive)
                                .setAppId(pickerProjectNumberDrive)
                                .setOrigin(pickerOriginDrive)
                                .setTitle("Selecione Fotos Romaneio e Troca")
                                .setCallback(pickerCallbackDrive)
                                .build();
                              picker.setVisible(true);
                            }}}});
                          }});
                        </script>
                        """
                        components.html(_picker_html_drive, height=520, scrolling=False)

            st.markdown("---")
            st.markdown("### 🏢 Criar espaço oficial pela Google Chat API")
            st.caption("O espaço de teste continua separado. A conta Google autorizada pelo OAuth será adicionada automaticamente como membro; outras pessoas podem ser adicionadas depois no Google Chat.")
            _nome_espaco_oficial = st.text_input(
                "Nome do novo espaço",
                value="HortiControl | Notificações Oficiais",
                key="cfg_nome_espaco_chat_oficial",
            )
            try:
                _cfg_chat_api = st.secrets.get("google_chat_api", {})
            except Exception:
                _cfg_chat_api = {}
            _chat_api_configurado = all(str(_cfg_chat_api.get(k, "")).strip() for k in ("client_id", "client_secret", "refresh_token"))
            if not _chat_api_configurado:
                st.info("Para habilitar a criação, configure client_id, client_secret e refresh_token em [google_chat_api] nos Secrets do Streamlit. O refresh_token precisa ter sido autorizado com os escopos chat.spaces.create e chat.messages.create.")
            if "_google_chat_space_create_request_id" not in st.session_state:
                st.session_state["_google_chat_space_create_request_id"] = str(uuid.uuid4())
            if st.button("➕ Criar espaço oficial", type="primary", key="btn_criar_espaco_chat_oficial", disabled=not _chat_api_configurado):
                if not _nome_espaco_oficial.strip():
                    st.error("Informe um nome para o espaço.")
                else:
                    with spinner_supernova("Criando espaço no Google Chat..."):
                        _espaco_chat_criado, _erro_criacao_chat = criar_espaco_google_chat_api(
                            _nome_espaco_oficial.strip(),
                            st.session_state["_google_chat_space_create_request_id"],
                        )
                    if _espaco_chat_criado:
                        st.session_state["_google_chat_space_oficial_criado"] = _espaco_chat_criado
                        st.success("Espaço oficial criado. A conta OAuth usada na chamada foi adicionada como membro.")
                        st.write(f"Nome: {_espaco_chat_criado.get('displayName', _nome_espaco_oficial.strip())}")
                        st.code(_espaco_chat_criado["name"], language="text")
                        st.caption("As operações reais continuam no espaço de teste até você solicitar a migração. Para simular sem gravar dados, escolha abaixo o espaço de teste ou o oficial.")
                    else:
                        st.error(f"Não foi possível criar o espaço: {_erro_criacao_chat}")

            _espaco_chat_salvo = st.session_state.get("_google_chat_space_oficial_criado")
            if _espaco_chat_salvo:
                st.caption(f"Espaço criado nesta sessão: {_espaco_chat_salvo.get('displayName', '')} — {_espaco_chat_salvo.get('name', '')}")

            st.markdown("---")
            st.markdown("### 🧪 Simulação do fluxo operacional")
            st.caption("Execute cada etapa separadamente para conferir em qual conversa do Google Chat a notificação aparece. Todas as mensagens terão identificação de TESTE e nenhum procedimento será gravado no banco de dados.")

            _lojas_teste_operacional = ["LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
            if "_id_roteiro_teste_operacional" not in st.session_state:
                st.session_state["_id_roteiro_teste_operacional"] = datetime.now(ZoneInfo("America/Manaus")).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6].upper()
            _loja_teste_key = "_loja_roteiro_teste_operacional"
            if _loja_teste_key not in st.session_state:
                st.session_state[_loja_teste_key] = loja_atual_usuario if loja_atual_usuario in _lojas_teste_operacional else _lojas_teste_operacional[0]

            _col_loja_teste, _col_destino_teste, _col_novo_roteiro = st.columns([2, 2, 1], vertical_alignment="bottom")
            with _col_loja_teste:
                _loja_teste_operacional = st.selectbox("Loja usada nas mensagens simuladas", _lojas_teste_operacional, key=_loja_teste_key)
            with _col_destino_teste:
                _destino_teste_label = st.selectbox(
                    "Destino das mensagens de simulação",
                    ["Espaço de teste (padrão)", "Espaço oficial"],
                    key="destino_simulacao_chat",
                )
                _destino_teste_chat = "oficial" if _destino_teste_label == "Espaço oficial" else "teste"
            with _col_novo_roteiro:
                if st.button("♻️ Novo roteiro", key="btn_novo_roteiro_teste_operacional", use_container_width=True):
                    st.session_state["_id_roteiro_teste_operacional"] = datetime.now(ZoneInfo("America/Manaus")).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6].upper()
                    st.rerun()

            _id_roteiro_teste = st.session_state["_id_roteiro_teste_operacional"]
            _ref_rom_teste = f"ROM-TESTE-{_id_roteiro_teste}"
            _nf_entrada_teste = f"NF-ENTRADA-TESTE-{_id_roteiro_teste}"
            _nf_transferencia_teste = f"NF-TRANSFERENCIA-TESTE-{_id_roteiro_teste}"
            _data_hora_teste = datetime.now(ZoneInfo("America/Manaus")).strftime("%d/%m/%Y %H:%M:%S")
            st.info(f"Roteiro ativo: {_id_roteiro_teste}. As etapas relacionadas reutilizam as mesmas referências para cair nos mesmos tópicos do fluxo real.")

            def _botao_etapa_teste_chat(rotulo, tipo_thread, referencia_thread, mensagem, chave_botao):
                if st.button(rotulo, key=chave_botao, use_container_width=True):
                    with spinner_supernova("Enviando etapa de teste ao Google Chat..."):
                        _ok_etapa, _enviadas_etapa, _total_etapa, _thread_etapa = _enviar_fluxo_teste_chat(tipo_thread, referencia_thread, [mensagem], destino=_destino_teste_chat)
                    if _ok_etapa:
                        st.success(f"Etapa enviada ({_enviadas_etapa}/{_total_etapa}). Confira o tópico: {_thread_etapa}")
                    else:
                        st.error(f"Falha no envio da etapa ({_enviadas_etapa}/{_total_etapa}). Confira os Logs do Streamlit Cloud.")

            _col_etapas_teste = st.columns(3)
            _etapas_teste_operacional = [
                ("1️⃣ Cadastrar romaneio", "romaneio", _ref_rom_teste,
                 "📋 *NOVO ROMANEIO CADASTRADO*\n"
                 f"Número: {_ref_rom_teste}\nOperação: Compra\nLoja: {_loja_teste_operacional}\n"
                 f"Fornecedora: FORNECEDOR DE TESTE\nConferente: {user_info['nome']}\n"
                 f"Cadastrado por: {user_info['nome']}\nData: {_data_hora_teste}\n"
                 "Itens: 1\nPrimeiro item: PRODUTO DE TESTE"),
                ("2️⃣ Atualizar romaneio", "romaneio", _ref_rom_teste,
                 "📋 *ATUALIZAÇÃO DO ROMANEIO RELACIONADO À TRATATIVA*\n"
                 f"Romaneio: {_ref_rom_teste}\nFornecedor: FORNECEDOR DE TESTE\nStatus anterior: Pendente\n"
                 f"Novo status: Nota Emitida\nData da atualização: {_data_hora_teste}\nAtualizado por: {user_info['nome']}"),
                ("3️⃣ Cadastrar bonificação", "bonificacao", _nf_entrada_teste,
                 "🎁 *NOVA BONIFICAÇÃO CADASTRADA*\n"
                 f"Nota fiscal: {_nf_entrada_teste}\nTipo: Bonificação\nLoja: {_loja_teste_operacional}\n"
                 "Produto: PRODUTO DE TESTE\nValor: R$ 100,00\nStatus: Disponível\n"
                 f"Data de entrada: {_data_hora_teste}\nCadastrado por: {user_info['nome']}"),
                ("4️⃣ Atualizar bonificação", "bonificacao", _nf_entrada_teste,
                 "✏️ *BONIFICAÇÃO ATUALIZADA*\n"
                 f"Nota fiscal: {_nf_entrada_teste}\nLoja: {_loja_teste_operacional}\nProduto: PRODUTO DE TESTE\n"
                 f"Status anterior: Disponível\nNovo status: Parcialmente Utilizada\nData da atualização: {_data_hora_teste}\n"
                 f"Atualizado por: {user_info['nome']}"),
                ("5️⃣ Cadastrar transferência", "bonificacao", _nf_transferencia_teste,
                 "🎁 *NOVA TRANSFERÊNCIA DE BONIFICAÇÃO CADASTRADA*\n"
                 f"Nota fiscal de transferência: {_nf_transferencia_teste}\nLoja: {_loja_teste_operacional}\n"
                 "Produto: PRODUTO DE TESTE\nValor: R$ 100,00\nStatus: Disponível\n"
                 f"Data de entrada: {_data_hora_teste}\nCadastrado por: {user_info['nome']}"),
                ("6️⃣ Baixa de avaria (parcial)", "bonificacao", _nf_entrada_teste,
                 "📉 *NOVA BAIXA DE AVARIA REGISTRADA*\n"
                 f"Loja: {_loja_teste_operacional}\nData: {_data_hora_teste}\n"
                 f"Nota de transferência utilizada: {_nf_transferencia_teste}\n"
                 f"Nota de entrada: {_nf_entrada_teste}\nProduto: PRODUTO DE TESTE\nQuantidade: 1,000 kg/cx\n"
                 "Valor utilizado: R$ 25,00\nSaldo após a baixa: R$ 75,00\nStatus da nota de entrada: Parcialmente Utilizada\n"
                 f"Registrado por: {user_info['nome']}"),
                ("7️⃣ Atualizar transferência", "bonificacao", _nf_transferencia_teste,
                 "🔄 *ATUALIZAÇÃO DE TRANSFERÊNCIA DE BONIFICAÇÃO*\n"
                 f"Nota de transferência: {_nf_transferencia_teste}\nStatus: Totalmente Utilizada\n"
                 f"Loja da baixa: {_loja_teste_operacional}\nNota de entrada vinculada: {_nf_entrada_teste}\n"
                 "Valor da avaria: R$ 25,00"),
                ("8️⃣ Atualizar baixa de avaria", "bonificacao", _nf_entrada_teste,
                 "✏️ *ATUALIZAÇÃO DE BAIXA DE AVARIA*\n"
                 f"Nota de transferência utilizada: {_nf_transferencia_teste}\nNota de entrada: {_nf_entrada_teste}\n"
                 f"Loja: {_loja_teste_operacional}\nProduto: PRODUTO DE TESTE\nQuantidade: 1,000 kg/cx\n"
                 "Valor utilizado: R$ 5,00\nSaldo após a baixa: R$ 70,00\nStatus da nota de entrada: Parcialmente Utilizada\n"
                 f"Data da atualização: {_data_hora_teste}\nAtualizado por: {user_info['nome']}"),
                ("9️⃣ Finalizar (saldo zero)", "bonificacao", _nf_entrada_teste,
                 "📉 *NOVA BAIXA DE AVARIA REGISTRADA — ETAPA FINAL DO TESTE*\n"
                 f"Loja: {_loja_teste_operacional}\nData: {_data_hora_teste}\n"
                 f"Nota de transferência utilizada: {_nf_transferencia_teste}\nNota de entrada: {_nf_entrada_teste}\n"
                 "Produto: PRODUTO DE TESTE\nValor utilizado: R$ 70,00\nSaldo após a baixa: R$ 0,00\n"
                 f"Status da nota de entrada: Totalmente Utilizada\nRegistrado por: {user_info['nome']}")
            ]
            for _idx_etapa, (_rotulo_etapa, _tipo_thread_etapa, _ref_thread_etapa, _mensagem_etapa, _chave_etapa) in enumerate(
                [(rotulo, tipo, ref, msg, f"btn_etapa_teste_operacional_{i}") for i, (rotulo, tipo, ref, msg) in enumerate(_etapas_teste_operacional, start=1)],
                start=1
            ):
                with _col_etapas_teste[(_idx_etapa - 1) % len(_col_etapas_teste)]:
                    _botao_etapa_teste_chat(_rotulo_etapa, _tipo_thread_etapa, _ref_thread_etapa, _mensagem_etapa, _chave_etapa)

            st.caption("Destinos esperados: as duas etapas de romaneio compartilham o tópico do romaneio; cadastro e atualização de bonificação compartilham o tópico da nota de entrada; cadastro e atualização da transferência compartilham o tópico da nota transferida; baixas e encerramento ficam no tópico da nota de entrada. Use “Novo roteiro” para começar outra simulação.")
            st.markdown("---")
            st.markdown("### 🔔 Notificações Nativas")
            notif_desktop_toggle = st.toggle(
                "Ativar Notificações na Tela (Desktop / Navegador)", 
                value=st.session_state.get("notif_desktop_toggle", False),
                help="Exibe alertas flutuantes no canto da tela estilo pop-up quando novos romaneios forem cadastrados."
            )
            st.session_state["notif_desktop_toggle"] = notif_desktop_toggle

            if notif_desktop_toggle:
                components.html("""
                <script>
                if ("Notification" in window && Notification.permission !== "granted") {
                    Notification.requestPermission();
                }
                </script>
                """, height=0)

            st.markdown("---")
            st.markdown("### 🖼️ Gerenciamento de Múltiplos Wallpapers e Temas")
            
            conn_w, db_tw = get_db_connection()
            try:
                cur_w = conn_w.cursor()
                cur_w.execute("SELECT id, nome FROM wallpapers ORDER BY id DESC")
                lista_wallpapers_db = cur_w.fetchall()
            except Exception:
                lista_wallpapers_db = []
            finally:
                conn_w.close()

            nomes_wallpapers_db = [w[1] for w in lista_wallpapers_db]

            opcoes_temas_bg = [
                "Logomarca Oficial Supernova",
                "Fundo Branco",
                "Verde Supernova (Escuro)",
                "Azul Corporativo Executivo",
                "Grafite High-Tech",
                "Imagem Personalizada (Upload)"
            ] + [f"Galeria: {w}" for w in nomes_wallpapers_db]

            tema_atual = st.session_state.get("tema_bg_selecionado", "Logomarca Oficial Supernova")
            idx_tema = opcoes_temas_bg.index(tema_atual) if tema_atual in opcoes_temas_bg else 0
            
            sel_tema_bg = st.selectbox(
                "Selecione o Estilo / Papel de Parede do Sistema (Individual)",
                options=opcoes_temas_bg,
                index=idx_tema,
                key="sel_tema_bg_input"
            )
            st.session_state["tema_bg_selecionado"] = sel_tema_bg

            if sel_tema_bg == "Logomarca Oficial Supernova":
                st.session_state["custom_bg_b64"] = b64_padrao_global
            elif sel_tema_bg.startswith("Galeria: "):
                nome_escolhido = sel_tema_bg.replace("Galeria: ", "")
                conn_w2, db_tw2 = get_db_connection()
                try:
                    cur_w2 = conn_w2.cursor()
                    cur_w2.execute("SELECT b64_dados FROM wallpapers WHERE nome = %s" if db_tw2 == "postgres" else "SELECT b64_dados FROM wallpapers WHERE nome = ?", (nome_escolhido,))
                    res_w = cur_w2.fetchone()
                    if res_w:
                        st.session_state["custom_bg_b64"] = res_w[0]
                finally:
                    conn_w2.close()

            elif sel_tema_bg == "Imagem Personalizada (Upload)":
                up_bg_file = st.file_uploader("Enviar Nova Imagem de Fundo (JPG/PNG)", type=["jpg", "jpeg", "png"], key="up_custom_bg_file")
                nome_novo_wp = st.text_input("Nome para salvar este Wallpaper na Galeria (Opcional)", value="")
                if up_bg_file is not None:
                    try:
                        bg_bytes = up_bg_file.getbuffer()
                        b64_new_bg = base64.b64encode(bg_bytes).decode('utf-8')
                        st.session_state["custom_bg_b64"] = b64_new_bg

                        if nome_novo_wp.strip():
                            conn_ins_w, db_tins_w = get_db_connection()
                            cur_iw = conn_ins_w.cursor()
                            try:
                                cur_iw.execute(
                                    "INSERT INTO wallpapers (nome, b64_dados) VALUES (%s, %s)" if db_tins_w == "postgres" else "INSERT INTO wallpapers (nome, b64_dados) VALUES (?, ?)",
                                    (nome_novo_wp.strip(), b64_new_bg)
                                )
                                conn_ins_w.commit()
                                st.success(f"Wallpaper '{nome_novo_wp}' salvo com sucesso na galeria!")
                            except Exception:
                                conn_ins_w.rollback()
                                st.warning("Já existe um wallpaper com esse nome. A imagem foi aplicada apenas na sessão.")
                            finally:
                                conn_ins_w.close()
                        else:
                            st.success("Imagem de fundo personalizada aplicada com sucesso!")
                    except Exception as e:
                        st.error(f"Erro ao processar imagem de fundo: {e}")
            
            col_salv_cfg1, col_salv_cfg2 = st.columns([2, 1])
            with col_salv_cfg1:
                if st.button("💾 Aplicar e Salvar Configurações", type="primary", key="btn_fechar_cfg_painel"):
                    with spinner_supernova("Salvando configurações..."):
                        conn_cfg, db_t_cfg = get_db_connection()
                        try:
                            cur_cfg = conn_cfg.cursor()
                            u_id = int(user_info["id"]) if db_t_cfg == "postgres" else user_info["id"]
                            bg_b64_val = st.session_state.get("custom_bg_b64", "")
                            notif_val = 1 if st.session_state.get("notif_desktop_toggle", False) else 0
                            tema_val = st.session_state.get("tema_bg_selecionado", "Logomarca Oficial Supernova")
                            
                            cur_cfg.execute(
                                "UPDATE usuarios SET tema_bg = %s, notif_desktop = %s, custom_bg_b64 = %s WHERE id = %s" if db_t_cfg == "postgres" else "UPDATE usuarios SET tema_bg = ?, notif_desktop = ?, custom_bg_b64 = ? WHERE id = ?",
                                (tema_val, notif_val, bg_b64_val, u_id)
                            )
                            conn_cfg.commit()
                            st.session_state["exibir_modal_config"] = False
                            st.success("Configurações salvas permanentemente com sucesso!")
                            st.rerun()
                        except Exception as e:
                            conn_cfg.rollback()
                            st.error(f"Erro ao salvar configurações: {e}")
                        finally:
                            conn_cfg.close()

    MENU_PERMISSOES_DISPONIVEIS = {
        "Romaneio de Recebimento - Hortifrúti": "📋 Romaneio de Recebimento",
        "Troca por Troca de Avarias": "🔄 Troca por Troca de Avarias",
        "Consultar Romaneios": "🗂️ Consultar Romaneios",
        "Consultar Trocas": "🔁 Consultar Troca por Troca",
        "Controle de Bonificação": "🎁 Controle de Bonificação",
        "Controle de Baixa de Avarias": "📉 Baixa de Avarias",
        "Relatórios & Gráficos": "📊 Relatórios & BI",
        "Gerenciar Cadastros (Produtos)": "🛒 Cadastros",
        "Gerenciar Usuários & Permissões": "👥 Usuários"
    }

    if is_conferente:
        opcoes_menu_map = {
            "📋 Romaneio de Recebimento": "Romaneio de Recebimento - Hortifrúti",
            "🔄 Troca por Troca de Avarias": "Troca por Troca de Avarias",
            "🔁 Consultar Troca por Troca": "Consultar Trocas"
        }
    elif is_auxiliar:
        opcoes_menu_map = {
            "📋 Romaneio de Recebimento": "Romaneio de Recebimento - Hortifrúti",
            "🔄 Troca por Troca de Avarias": "Troca por Troca de Avarias",
            "🗂️ Consultar Romaneios": "Consultar Romaneios",
            "🔁 Consultar Troca por Troca": "Consultar Trocas",
            "🎁 Controle de Bonificação": "Controle de Bonificação",
            "🛒 Cadastros": "Gerenciar Cadastros (Produtos)"
        }
    else:
        opcoes_menu_map = {
            "📋 Romaneio de Recebimento": "Romaneio de Recebimento - Hortifrúti",
            "🔄 Troca por Troca de Avarias": "Troca por Troca de Avarias",
            "🗂️ Consultar Romaneios": "Consultar Romaneios",
            "🔁 Consultar Troca por Troca": "Consultar Trocas",
            "🎁 Controle de Bonificação": "Controle de Bonificação",
            "📉 Baixa de Avarias": "Controle de Baixa de Avarias",
            "📊 Relatórios & BI": "Relatórios & Gráficos",
            "🛒 Cadastros": "Gerenciar Cadastros (Produtos)",
            "👥 Usuários": "Gerenciar Usuários & Permissões"
        }

    _menus_user = user_info.get("menus_permitidos") or []
    if str(user_info.get("login", "")).strip() != "908" and _menus_user:
        opcoes_menu_map = {label: destino for label, destino in opcoes_menu_map.items() if destino in _menus_user}
    if not opcoes_menu_map:
        opcoes_menu_map = {"📋 Romaneio de Recebimento": "Romaneio de Recebimento - Hortifrúti"}

    menu_selecionado_label = st.radio(
        "Menu de Navegação Principal",
        list(opcoes_menu_map.keys()),
        horizontal=True,
        label_visibility="collapsed",
        key="menu_navegacao_principal_radio"
    )
    menu = opcoes_menu_map[menu_selecionado_label]
    if "ultimo_menu_ativo" not in st.session_state:
        st.session_state["ultimo_menu_ativo"] = menu
    elif st.session_state["ultimo_menu_ativo"] != menu:
        st.session_state["ultimo_menu_ativo"] = menu
    st.markdown("---")
    

    # ---------------------------------------------------------
    # TROCA POR TROCA DE AVARIAS - FORMULÁRIO DIGITAL INDEPENDENTE
    # ---------------------------------------------------------
    def _canvas_assinatura_b64(canvas_obj):
        if canvas_obj is None or getattr(canvas_obj, "image_data", None) is None:
            return ""
        arr = canvas_obj.image_data.astype("uint8")
        # O canvas tem fundo branco; considera assinatura válida se houver pixels escuros.
        if not (arr[:, :, :3] < 235).any():
            return ""
        imagem = Image.fromarray(arr)
        buff = io.BytesIO()
        imagem.save(buff, format="PNG")
        return base64.b64encode(buff.getvalue()).decode("utf-8")

    def _pdf_termo_troca(dados, itens, assinatura_resp_b64, assinatura_forn_b64):
        buff = io.BytesIO()
        doc = SimpleDocTemplate(buff, pagesize=letter, rightMargin=34, leftMargin=34, topMargin=28, bottomMargin=28)
        styles = getSampleStyleSheet()
        story = []
        _logo_pdf_troca = buscar_caminho_logo()
        if _logo_pdf_troca and os.path.exists(_logo_pdf_troca):
            try:
                story.append(RLImage(_logo_pdf_troca, width=85, height=42))
                story.append(Spacer(1, 4))
            except Exception:
                pass
        story += [
            Paragraph("<b>SUPER NOVA CIDADE</b>", styles["Title"]),
            Paragraph(f"CNPJ: {_cnpj_filial_supernova(dados.get('setor'))}", styles["Normal"]),
            Spacer(1, 8),
            Paragraph("<b>TERMO DE FORMALIZAÇÃO DE TROCA POR AVARIA</b>", styles["Heading2"]),
            Spacer(1, 10),
            Paragraph(f"<b>Data da Operação:</b> {dados['data']} &nbsp;&nbsp; <b>Número do Controle:</b> {dados['numero']}", styles["Normal"]),
            Paragraph(f"<b>Setor / Loja:</b> {dados['setor']} &nbsp;&nbsp; <b>Fornecedor:</b> {dados['fornecedor']}", styles["Normal"]),
            Spacer(1, 10),
            Paragraph("Pelo presente instrumento, as partes formalizam a substituição de produtos identificados com avarias, conforme listagem detalhada abaixo:", styles["Normal"]),
            Spacer(1, 8),
            Paragraph("<b>PRODUTOS TROCADOS</b>", styles["Heading3"])
        ]
        tabela_dados = [["CÓDIGO", "DESCRIÇÃO DO PRODUTO", "QUANTIDADE", "UNIDADE"]]
        for it in itens:
            tabela_dados.append([it.get("codigo", "") or "-", it["descricao"], f"{it['quantidade']:g}", it["unidade"]])
        tabela = Table(tabela_dados, colWidths=[90, 260, 85, 70], repeatRows=1)
        tabela.setStyle(TableStyle([
            ("GRID", (0,0), (-1,-1), 0.5, colors.grey),
            ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#E8F0E8")),
            ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
            ("FONTSIZE", (0,0), (-1,-1), 8),
            ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
            ("TOPPADDING", (0,0), (-1,-1), 6),
            ("BOTTOMPADDING", (0,0), (-1,-1), 6)
        ]))
        story += [tabela, Spacer(1, 12), Paragraph("<b>OBSERVAÇÕES</b>", styles["Normal"]),
                  Paragraph((dados.get("observacoes") or "—").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"), styles["Normal"]),
                  Spacer(1, 18)]
        def assinatura_img(b64):
            try:
                raw = base64.b64decode(b64)
                im = RLImage(io.BytesIO(raw), width=190, height=65)
                im._restrictSize(190, 65)
                return im
            except Exception:
                return ""
        sig_resp = assinatura_img(assinatura_resp_b64)
        sig_forn = assinatura_img(assinatura_forn_b64)
        assinaturas = Table([
            [sig_forn, sig_resp],
            ["________________________________", "________________________________"],
            ["REPRESENTANTE DO FORNECEDOR", "RESPONSÁVEL PELA AVARIA"]
        ], colWidths=[270, 270], rowHeights=[70, 20, 25])
        assinaturas.setStyle(TableStyle([
            ("ALIGN", (0,0), (-1,-1), "CENTER"),
            ("VALIGN", (0,0), (-1,-1), "BOTTOM"),
            ("FONTSIZE", (0,0), (-1,-1), 8),
            ("TOPPADDING", (0,0), (-1,-1), 4)
        ]))
        story += [assinaturas, Spacer(1, 14),
                  Paragraph("Este documento serve como comprovante de movimentação de estoque para fins de conferência e prestação de contas.", styles["Normal"])]
        doc.build(story, onFirstPage=desenhar_fundo_pdf, onLaterPages=desenhar_fundo_pdf)
        buff.seek(0)
        return buff.getvalue()

    if menu == "Troca por Troca de Avarias":
        _logo_troca = buscar_caminho_logo()
        _lc, _tc = st.columns([0.12, 3.88], vertical_alignment="center")
        with _lc:
            if _logo_troca and os.path.exists(_logo_troca): st.image(_logo_troca, width=48)
            else: st.markdown("🔄")
        with _tc: st.title("Troca por Troca de Avarias")
        st.caption("Registre a troca e acompanhe o status até a substituição ser concluída.")
        if "troca_itens_digitais" not in st.session_state: st.session_state["troca_itens_digitais"] = []
        if "troca_form_suffix" not in st.session_state: st.session_state["troca_form_suffix"] = 0
        sufixo_troca = st.session_state["troca_form_suffix"]
        _flash_mostrar("troca")
        _flash_mostrar("troca_drive")
        _date_key_t = f"troca_data_text_{sufixo_troca}"
        if _date_key_t not in st.session_state: st.session_state[_date_key_t] = datetime.now(ZoneInfo("America/Manaus")).strftime("%d/%m/%Y")
        def _formatar_data_troca():
            st.session_state[_date_key_t] = _aplicar_mascara_data_str(st.session_state.get(_date_key_t, ""))
        st.text_input("Data da Operação", key=_date_key_t, max_chars=10, placeholder="", on_change=_formatar_data_troca)
        try: data_troca = datetime.strptime(st.session_state[_date_key_t], "%d/%m/%Y").date()
        except Exception: data_troca = None
        chave_num_troca = f"troca_num_{sufixo_troca}"
        if not re.fullmatch(r"\d{6}", str(st.session_state.get(chave_num_troca, ""))):
            st.session_state[chave_num_troca] = gerar_identificador_numerico_curto("troca_avarias")
        def _sanitizar_numero_troca():
            st.session_state[chave_num_troca] = re.sub(r"\D", "", str(st.session_state.get(chave_num_troca, "")))
        numero_troca = st.text_input(
            "Número do Controle",
            key=chave_num_troca,
            max_chars=6,
            on_change=_sanitizar_numero_troca,
        )
        setor_troca = st.text_input("Setor / Loja", value=str(loja_atual_usuario or ""), key=f"troca_setor_{sufixo_troca}")

        _forns_t = carregar_fornecedores_cached()
        _kf = f"troca_forn_sel_{sufixo_troca}"; _kfc = f"troca_forn_cod_{sufixo_troca}"
        _kq_forn_t = f"troca_forn_busca_{sufixo_troca}"
        _kr_forn_t = f"troca_forn_resultado_{sufixo_troca}"
        def _troca_forn_busca_enter():
            _q = str(st.session_state.get(_kq_forn_t, "") or "").strip()
            st.session_state[_kr_forn_t] = _q
            st.session_state[_kf] = None
            st.session_state[_kfc] = ""
        def _troca_forn_change():
            _v = st.session_state.get(_kf)
            st.session_state[_kfc] = str(_v[1] or "").strip() if _v else ""
        st.text_input(
            "Pesquisar fornecedor por código ou nome",
            key=_kq_forn_t,
            placeholder="",
            on_change=_troca_forn_busca_enter,
        )
        _q_forn_t = str(st.session_state.get(_kr_forn_t, "") or "").strip()
        if _q_forn_t:
            if _q_forn_t.isdigit():
                _forns_resultado_t = [f for f in _forns_t if str(f[1] or "").strip() == _q_forn_t]
            else:
                _q_norm_forn_t = _q_forn_t.casefold()
                _forns_resultado_t = [
                    f for f in _forns_t
                    if _q_norm_forn_t in str(f[0] or "").casefold()
                    or _q_norm_forn_t == str(f[1] or "").strip().casefold()
                ]
        else:
            _forns_resultado_t = []
        if _q_forn_t and not _forns_resultado_t:
            st.info("Nenhum fornecedor encontrado para esse código ou nome.")
        if len(_forns_resultado_t) == 1:
            _forn_sel = _forns_resultado_t[0]
            st.session_state[_kf] = _forn_sel
            st.session_state[_kfc] = str(_forn_sel[1] or "").strip()
        elif len(_forns_resultado_t) > 1:
            _forn_sel = st.selectbox(
                "Fornecedor",
                [None] + _forns_resultado_t,
                format_func=lambda x: "" if x is None else f"{x[0]} | Código: {x[1] or ''}",
                placeholder=" ",
                key=_kf,
                on_change=_troca_forn_change,
            )
        else:
            _forn_sel = None
            st.session_state[_kf] = None
            st.session_state[_kfc] = ""
        if _kfc not in st.session_state:
            st.session_state[_kfc] = str(_forn_sel[1] or "").strip() if _forn_sel else ""

        st.markdown("### Produtos avariados para troca")
        _prods_t = carregar_produtos_cached()
        _kp=f"troca_prod_sel_{sufixo_troca}"; _kpc=f"troca_prod_cod_{sufixo_troca}"; _kpbar=f"troca_prod_bar_{sufixo_troca}"
        def _troca_prod_change():
            _v=st.session_state.get(_kp); st.session_state[_kpc]=str(_v[0] or "") if _v else ""; st.session_state[_kpbar]=str(_v[1] or "") if _v else ""
        _troca_prod_col, _troca_scan_col = st.columns([3, 2], vertical_alignment="bottom")
        with _troca_prod_col:
            with st.form(key=f"troca_prod_search_form_{sufixo_troca}"):
                _q_prod_t = st.text_input("Buscar produto por código ou descrição", key=f"troca_prod_search_{sufixo_troca}", placeholder="")
                _q_prod_t_btn = st.form_submit_button("🔎 Pesquisar")
            if _q_prod_t_btn:
                st.session_state[f"troca_prod_search_result_{sufixo_troca}"] = _q_prod_t.strip()
            _query_t = str(st.session_state.get(f"troca_prod_search_result_{sufixo_troca}", "")).strip().lower()
            _matches_t = buscar_produtos_exatos(_prods_t, _query_t) if _query_t else []
            if len(_matches_t) == 1:
                st.session_state[_kp] = _matches_t[0]
            elif _kp in st.session_state and st.session_state[_kp] not in _matches_t:
                st.session_state[_kp] = None
            if _matches_t:
                _prod_sel=st.selectbox("Resultados encontrados", [None]+_matches_t,
                    format_func=lambda x: "" if x is None else f"{x[2]} | Código: {x[0] or '—'} | Barras: {x[1] or '—'}",
                    key=_kp,on_change=_troca_prod_change)
            elif _query_t:
                st.info("Nenhum produto encontrado. Código interno e código de barras são pesquisados por correspondência exata.")
                _prod_sel=None
            else:
                _prod_sel=None
        with _troca_scan_col:
            _scan_key_t=f"troca_camera_scan_{sufixo_troca}"
            def _troca_camera_scan_change():
                _scan_state=st.session_state.get(_scan_key_t,{})
                _scan_code=_scan_state.get("scanned","") if isinstance(_scan_state,dict) else getattr(_scan_state,"scanned","")
                if _scan_code: st.session_state[f"troca_prod_search_result_{sufixo_troca}"]=str(_scan_code).strip()
            _scan_result_t=_render_camera_barcode_scanner(_scan_key_t,_troca_camera_scan_change)
            _scan_code_t=getattr(_scan_result_t,"scanned",None) if _scan_result_t is not None else None
            if _scan_code_t and str(st.session_state.get(f"troca_prod_search_result_{sufixo_troca}","")) != str(_scan_code_t).strip():
                st.session_state[f"troca_prod_search_result_{sufixo_troca}"]=str(_scan_code_t).strip()
                st.rerun()
        if _kpc not in st.session_state: st.session_state[_kpc]=str(_prod_sel[0] or "") if _prod_sel else ""
        if _kpbar not in st.session_state: st.session_state[_kpbar]=str(_prod_sel[1] or "") if _prod_sel else ""
        # Código interno e barras são preenchidos a partir do produto selecionado,
        # sem campos visuais redundantes.
        _unit=str(_prod_sel[3] or "UN").upper() if _prod_sel else "UN"
        _un=_unit
        _qtd=st.number_input("Quantidade",min_value=0.001,value=1.0,step=1.0,key=f"troca_qtd_{sufixo_troca}")
        if st.button("➕ Adicionar produto avariado",key=f"troca_add_{sufixo_troca}"):
            if not _prod_sel: st.warning("Selecione um produto cadastrado.")
            else:
                st.session_state["troca_itens_digitais"].append({"codigo":str(_prod_sel[0] or ""),"codigo_barras":str(_prod_sel[1] or ""),"descricao":str(_prod_sel[2]),"quantidade":float(_qtd),"unidade":_un})
                st.rerun()
        if st.session_state["troca_itens_digitais"]:
            st.dataframe(pd.DataFrame([{"Código":x["codigo"] or "—","Produto":x["descricao"],"Quantidade":x["quantidade"],"Unidade":x["unidade"]} for x in st.session_state["troca_itens_digitais"]]),use_container_width=True,hide_index=True)
            _ri=st.selectbox("Produto para remover",range(len(st.session_state["troca_itens_digitais"])),format_func=lambda i:f"{i+1}. {st.session_state['troca_itens_digitais'][i]['descricao']}",key=f"troca_rem_sel_{sufixo_troca}")
            if st.button("🗑️ Remover produto",key=f"troca_rem_{sufixo_troca}"): st.session_state["troca_itens_digitais"].pop(_ri); st.rerun()
        _obs_t=st.text_area("Observações",key=f"troca_obs_{sufixo_troca}")
        st.markdown("### Foto da operação")
        _foto_operacao_t = st.file_uploader(
            "Anexar foto da avaria / operação",
            type=["jpg", "jpeg", "png"],
            accept_multiple_files=False,
            key=f"troca_foto_{sufixo_troca}"
        )
        if _foto_operacao_t:
            st.image(_foto_operacao_t, caption="Foto anexada", use_container_width=True)
        st.markdown("### Assinaturas digitais")
        _as1,_as2=st.columns(2)
        with _as1:
            st.write("**Responsável pela avaria / Conferente**")
            _sig_resp=st_canvas(stroke_width=3,stroke_color="#000000",background_color="#FFFFFF",height=120,width=280,drawing_mode="freedraw",return_image_data=True,key=f"troca_sig_resp_{sufixo_troca}")
        with _as2:
            st.write("**Representante do fornecedor**")
            _sig_forn=st_canvas(stroke_width=3,stroke_color="#000000",background_color="#FFFFFF",height=120,width=280,drawing_mode="freedraw",return_image_data=True,key=f"troca_sig_forn_{sufixo_troca}")

        if st.button("💾 Registrar Troca por Troca",type="primary",key=f"troca_salvar_{sufixo_troca}"):
            _sig_r_b64=_canvas_assinatura_b64(_sig_resp); _sig_f_b64=_canvas_assinatura_b64(_sig_forn)
            _forn=_forn_sel[0] if _forn_sel else ""; _cod_f=str(_forn_sel[1] or "") if _forn_sel else ""
            if not numero_troca.strip(): st.error("Informe o número de controle.")
            elif data_troca is None: st.error("Informe uma data válida no formato DD/MM/AAAA.")
            elif not setor_troca.strip() or not _forn: st.error("Selecione o fornecedor cadastrado e informe o setor/loja.")
            elif not st.session_state["troca_itens_digitais"]: st.error("Adicione pelo menos um produto.")
            elif not _foto_operacao_t: st.error("Registre uma foto da operação.")
            elif not _sig_r_b64 or not _sig_f_b64: st.error("As duas assinaturas são obrigatórias.")
            else:
                _foto_operacao_b64 = base64.b64encode(_foto_operacao_t.getvalue()).decode("utf-8")
                _dados={"numero":numero_troca.strip(),"data":data_troca.strftime("%d/%m/%Y"),"setor":setor_troca.strip(),"fornecedor":_forn,"codigo_fornecedor":_cod_f,"observacoes":_obs_t,"foto_operacao_b64":_foto_operacao_b64}
                _conn_t=None
                try:
                    _conn_t,_db_t=get_db_connection(); _cur_t=_conn_t.cursor()
                    _sql_t="""INSERT INTO troca_avarias (numero_controle,data_operacao,setor_loja,fornecedor,codigo_fornecedor,conferente,observacoes,assinatura_responsavel_b64,assinatura_fornecedor_b64,status,numero_romaneio,foto_operacao_b64) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""" if _db_t=="postgres" else """INSERT INTO troca_avarias (numero_controle,data_operacao,setor_loja,fornecedor,codigo_fornecedor,conferente,observacoes,assinatura_responsavel_b64,assinatura_fornecedor_b64,status,numero_romaneio,foto_operacao_b64) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"""
                    _vals=(_dados["numero"],_dados["data"],_dados["setor"],_forn,_cod_f,user_info["nome"],_obs_t,_sig_r_b64,_sig_f_b64,"Troca pendente","",_foto_operacao_b64)
                    _cur_t.execute(_sql_t,_vals); _id_t=_cur_t.fetchone()[0] if _db_t=="postgres" else _cur_t.lastrowid
                    _sql_hist_t="INSERT INTO troca_avarias_historico (troca_id,status_anterior,status_novo,alterado_por,observacao) VALUES (%s,%s,%s,%s,%s)" if _db_t=="postgres" else "INSERT INTO troca_avarias_historico (troca_id,status_anterior,status_novo,alterado_por,observacao) VALUES (?,?,?,?,?)"
                    _cur_t.execute(_sql_hist_t,(_id_t,None,"Troca pendente",user_info["nome"],"Tratativa criada"))
                    for _it in st.session_state["troca_itens_digitais"]:
                        _sql_i="INSERT INTO troca_avarias_itens (troca_id,codigo_produto,descricao_produto,quantidade,unidade) VALUES (%s,%s,%s,%s,%s)" if _db_t=="postgres" else "INSERT INTO troca_avarias_itens (troca_id,codigo_produto,descricao_produto,quantidade,unidade) VALUES (?,?,?,?,?)"
                        _cur_t.execute(_sql_i,(_id_t,_it["codigo"],_it["descricao"],_it["quantidade"],_it["unidade"]))
                    _conn_t.commit(); _limpar_cache_bi()
                    st.session_state["ultimo_pdf_troca_bytes"]=_pdf_termo_troca(_dados,st.session_state["troca_itens_digitais"],_sig_r_b64,_sig_f_b64)
                    st.session_state["ultimo_num_troca"]=_dados["numero"]
                    _link_foto_troca_drive, _erro_foto_troca_drive = enviar_anexo_google_drive(
                        f"Troca_{_dados['numero']}_{_foto_operacao_t.name}",
                        _foto_operacao_t.getvalue(),
                        getattr(_foto_operacao_t, "type", None),
                    )
                    _link_pdf_troca_drive, _erro_pdf_troca_drive = enviar_anexo_google_drive(
                        f"Termo_Troca_Avaria_{_dados['numero']}.pdf",
                        st.session_state["ultimo_pdf_troca_bytes"],
                        "application/pdf",
                    )
                    _itmsg="\n".join([f"• {it['descricao']} | cód. {it['codigo'] or 'N/A'} | {it['quantidade']:g} {it['unidade']}" for it in st.session_state["troca_itens_digitais"]])
                    _msg=("🔄 NOVA TROCA POR AVARIA REGISTRADA\n"+f"Controle: {_dados['numero']}\nData: {_dados['data']}\nLoja: {_dados['setor']}\nFornecedor: {_forn} (cód. {_cod_f or 'N/A'})\nResponsável: {user_info['nome']}\nRegistrado por: {user_info['nome']}\nStatus: Troca pendente\nItens:\n"+_itmsg)
                    if _link_foto_troca_drive:
                        _msg += f"\n\n📎 Foto da operação no Drive: {_link_foto_troca_drive}"
                    if _link_pdf_troca_drive:
                        _msg += f"\n📄 Termo da troca (PDF): {_link_pdf_troca_drive}"
                    _thread_ref=_dados["numero"]
                    _thread_key=_thread_key_google_chat("troca", _thread_ref)
                    _chat_ok=enviar_notificacao_google_chat(_msg,thread_key=_thread_key)
                    if st.session_state.get("notif_desktop_toggle",False): emitir_notificacao_desktop_web(titulo=f"🔄 Troca pendente {_dados['numero']}",mensagem=f"Fornecedor: {_forn} | Itens: {len(st.session_state['troca_itens_digitais'])}")
                    st.session_state["troca_itens_digitais"]=[]; st.session_state["troca_form_suffix"]+=1
                    if _chat_ok: _flash_guardar("troca", "success", f"Troca {_dados['numero']} registrada e notificada no Google Chat. Status: Troca pendente.")
                    else: _flash_guardar("troca", "warning", f"Troca {_dados['numero']} registrada, mas o aviso no Google Chat não foi confirmado. Confira os Logs/Secrets.")
                    if _erro_foto_troca_drive or _erro_pdf_troca_drive:
                        _flash_guardar("troca_drive", "warning", "Troca registrada, mas um ou mais anexos não foram enviados ao Drive. Confira a configuração do Google Drive.")
                    st.rerun()
                except Exception as _e_t:
                    try: _conn_t.rollback()
                    except Exception: pass
                    st.error(f"Não foi possível registrar a troca: {_e_t}")
                finally:
                    try:
                        if _conn_t: _conn_t.close()
                    except Exception: pass
        if "ultimo_pdf_troca_bytes" in st.session_state:
            st.success(f"Termo **{st.session_state.get('ultimo_num_troca','')}** pronto para download.")
            st.download_button("📥 Baixar Termo de Troca por Avaria (PDF)",data=st.session_state["ultimo_pdf_troca_bytes"],file_name=f"Termo_Troca_Avaria_{st.session_state.get('ultimo_num_troca','troca')}.pdf",mime="application/pdf",type="primary",key="download_termo_troca")

    if menu == "Consultar Trocas":
        st.title("🔁 Consulta de Troca por Troca")
        st.caption("As trocas ficam organizadas por loja. Selecione a pasta da loja e depois o registro para consultar ou atualizar.")
        _conn_c,_db_c=get_db_connection()
        try:
            # Carrega apenas os dados leves da lista; anexos são buscados no registro selecionado.
            _df_t=pd.read_sql_query("SELECT id,numero_controle,data_operacao,setor_loja,fornecedor,codigo_fornecedor,conferente,observacoes,status FROM troca_avarias ORDER BY id DESC",_conn_c)
        finally: _conn_c.close()
        if _df_t.empty:
            st.info("Ainda não há trocas registradas.")
        else:
            _df_t["status"]=_df_t["status"].fillna("Troca pendente").replace("","Troca pendente")
            _df_t["setor_loja"]=_df_t["setor_loja"].fillna("Loja não informada").astype(str).str.strip().replace("","Loja não informada")
            _lojas_t=sorted(_df_t["setor_loja"].unique().tolist(),key=lambda x:x.lower())
            _loja_sel_t=st.selectbox("📁 Pasta da loja",_lojas_t,key="consulta_troca_pasta_loja")
            _df_loja_t=_df_t[_df_t["setor_loja"]==_loja_sel_t].copy()
            st.subheader(f"📂 {_loja_sel_t}")
            _show_t=_df_loja_t.rename(columns={"numero_controle":"Nº Controle","data_operacao":"Data","setor_loja":"Loja","fornecedor":"Fornecedor","codigo_fornecedor":"Cód. Fornecedor","conferente":"Responsável","status":"Status"})
            st.dataframe(_show_t[["Nº Controle","Data","Loja","Fornecedor","Cód. Fornecedor","Responsável","Status"]],use_container_width=True,hide_index=True)
            _opts_t=[(int(r["id"]),f"Controle {r['numero_controle']} | {r['fornecedor']} | {r['data_operacao']} | {r['status']}") for _,r in _df_loja_t.iterrows()]
            _sel_t=st.selectbox("Selecione uma troca dentro desta loja",_opts_t,format_func=lambda x:x[1],key="consulta_troca_individual")
            if _sel_t:
                _idc=_sel_t[0]; _rowc=_df_loja_t[_df_loja_t["id"]==_idc].iloc[0]
                st.markdown(f"### Tratativa — Controle {_rowc['numero_controle']}")
                _conn_det,_db_det=get_db_connection()
                try:
                    _q_det="SELECT foto_operacao_b64,assinatura_responsavel_b64,assinatura_fornecedor_b64 FROM troca_avarias WHERE id = %s" if _db_det=="postgres" else "SELECT foto_operacao_b64,assinatura_responsavel_b64,assinatura_fornecedor_b64 FROM troca_avarias WHERE id = ?"
                    _cur_det=_conn_det.cursor()
                    _cur_det.execute(_q_det,(int(_idc) if _db_det=="postgres" else _idc,))
                    _det_troca=_cur_det.fetchone()
                finally: _conn_det.close()
                _foto_t_consulta=_det_troca[0] if _det_troca else None
                _sig_resp_consulta=_det_troca[1] if _det_troca else ""
                _sig_forn_consulta=_det_troca[2] if _det_troca else ""
                st.write(f"**Loja:** {_rowc['setor_loja']}")
                st.write(f"**Fornecedor:** {_rowc['fornecedor']} | **Código:** {_rowc['codigo_fornecedor'] or 'N/A'}")
                st.write(f"**Responsável:** {_rowc['conferente']}")
                st.write(f"**Observações:** {_rowc['observacoes'] or '—'}")
                if _foto_t_consulta:
                    try: st.image(base64.b64decode(_foto_t_consulta), caption="Foto registrada na operação", use_container_width=True)
                    except Exception: st.warning("Não foi possível abrir a foto registrada.")
                _conn_i,_=get_db_connection()
                try:
                    _q_i="SELECT codigo_produto,descricao_produto,quantidade,unidade FROM troca_avarias_itens WHERE troca_id = %s ORDER BY id" if _db_c=="postgres" else "SELECT codigo_produto,descricao_produto,quantidade,unidade FROM troca_avarias_itens WHERE troca_id = ? ORDER BY id"
                    _df_i=pd.read_sql_query(_q_i,_conn_i,params=(_idc,))
                finally: _conn_i.close()
                if not _df_i.empty: st.dataframe(_df_i.rename(columns={"codigo_produto":"Código","descricao_produto":"Produto","quantidade":"Quantidade","unidade":"Unidade"}),use_container_width=True,hide_index=True)
                _dados_pdf_consulta = {
                    "numero": str(_rowc["numero_controle"]),
                    "data": str(_rowc["data_operacao"]),
                    "setor": str(_rowc["setor_loja"]),
                    "fornecedor": str(_rowc["fornecedor"]),
                    "observacoes": _rowc["observacoes"] or "",
                }
                _itens_pdf_consulta = [
                    {
                        "codigo": str(_item_pdf["codigo_produto"] or ""),
                        "descricao": str(_item_pdf["descricao_produto"] or ""),
                        "quantidade": float(_item_pdf["quantidade"] or 0),
                        "unidade": str(_item_pdf["unidade"] or ""),
                    }
                    for _, _item_pdf in _df_i.iterrows()
                ]
                _pdf_consulta_bytes = _pdf_termo_troca(
                    _dados_pdf_consulta,
                    _itens_pdf_consulta,
                    _sig_resp_consulta or "",
                    _sig_forn_consulta or "",
                )
                _nome_pdf_consulta = re.sub(r"[^A-Za-z0-9_-]", "-", _dados_pdf_consulta["numero"])
                st.download_button(
                    "📄 Gerar PDF da troca",
                    data=_pdf_consulta_bytes,
                    file_name=f"Termo_Troca_Avaria_{_nome_pdf_consulta}.pdf",
                    mime="application/pdf",
                    key=f"download_pdf_consulta_troca_{_idc}",
                )
                _conn_h,_db_h=get_db_connection()
                try:
                    _q_h="SELECT status_anterior,status_novo,alterado_por,data_hora,observacao FROM troca_avarias_historico WHERE troca_id = %s ORDER BY id DESC" if _db_h=="postgres" else "SELECT status_anterior,status_novo,alterado_por,data_hora,observacao FROM troca_avarias_historico WHERE troca_id = ? ORDER BY id DESC"
                    _df_h=pd.read_sql_query(_q_h,_conn_h,params=(int(_idc) if _db_h=="postgres" else _idc,))
                finally: _conn_h.close()
                st.markdown("#### Histórico da tratativa")
                if not _df_h.empty:
                    st.dataframe(_df_h.rename(columns={"status_anterior":"Status anterior","status_novo":"Status atualizado","alterado_por":"Alterado por","data_hora":"Data/Hora","observacao":"Observação"}),use_container_width=True,hide_index=True)
                _statusopts=["Troca pendente","Troca realizada"]; _curstatus=str(_rowc["status"] or "Troca pendente")
                _idxstatus=_statusopts.index(_curstatus) if _curstatus in _statusopts else 0
                _newstatus=st.selectbox("Status atual no sistema da troca",_statusopts,index=_idxstatus,key=f"status_troca_{_idc}")
                _obs_status=st.text_input("Observação da atualização (opcional)",key=f"obs_status_troca_{_idc}")
                if st.button("💾 Salvar status da troca",key=f"salvar_status_troca_{_idc}"):
                    if _newstatus==_curstatus:
                        st.info("O status não foi alterado; nenhuma notificação foi enviada.")
                    else:
                        _conn_s,_db_s=get_db_connection()
                        try:
                            _cur_s=_conn_s.cursor()
                            _cur_s.execute("UPDATE troca_avarias SET status = %s WHERE id = %s" if _db_s=="postgres" else "UPDATE troca_avarias SET status = ? WHERE id = ?",(_newstatus,int(_idc) if _db_s=="postgres" else _idc))
                            _sql_h="INSERT INTO troca_avarias_historico (troca_id,status_anterior,status_novo,alterado_por,observacao) VALUES (%s,%s,%s,%s,%s)" if _db_s=="postgres" else "INSERT INTO troca_avarias_historico (troca_id,status_anterior,status_novo,alterado_por,observacao) VALUES (?,?,?,?,?)"
                            _cur_s.execute(_sql_h,(_idc,_curstatus,_newstatus,user_info["nome"],_obs_status.strip()))
                            _conn_s.commit()
                            _thread_key=_thread_key_google_chat("troca", str(_rowc["numero_controle"]))
                            _msg_status=("🔁 ATUALIZAÇÃO DA TRATATIVA DE TROCA POR AVARIA\n"
                                +f"Controle: {_rowc['numero_controle']}\nLoja: {_rowc['setor_loja']}\n"
                                +f"Fornecedor: {_rowc['fornecedor']}\nStatus anterior: {_curstatus}\nNovo status: {_newstatus}\n"
                                +f"Data da atualização: {datetime.now(ZoneInfo('America/Manaus')).strftime('%d/%m/%Y %H:%M:%S')}\n"
                                +f"Atualizado por: {user_info['nome']}\nObservação: {_obs_status.strip() or '—'}")
                            _chat_status_ok=enviar_notificacao_google_chat(_msg_status,thread_key=_thread_key)
                            if st.session_state.get("notif_desktop_toggle",False):
                                emitir_notificacao_desktop_web(titulo=f"🔁 Status atualizado — {_rowc['numero_controle']}",mensagem=f"{_curstatus} → {_newstatus}")
                            if _chat_status_ok: st.success("Status e histórico atualizados. Aviso enviado na conversa da tratativa no Google Chat.")
                            else: st.warning("Status e histórico salvos, mas o Google Chat não confirmou o envio. Confira os Logs/Secrets.")
                            st.rerun()
                        except Exception as _e_s:
                            _conn_s.rollback(); st.error(f"Erro ao atualizar status: {_e_s}")
                        finally: _conn_s.close()

    if menu == "Romaneio de Recebimento - Hortifrúti":
        logo_path_header = buscar_caminho_logo()
        col_tit_logo, col_tit_txt = st.columns([0.1, 3.9], vertical_alignment="center")
        with col_tit_logo:
            if logo_path_header and os.path.exists(logo_path_header):
                st.image(logo_path_header, width=45)
            else:
                st.markdown("📋")
        with col_tit_txt:
            st.title("Romaneio de Recebimento - Hortifrúti")

        if "form_key_suffix" not in st.session_state: st.session_state["form_key_suffix"] = 0
        if "item_key_suffix" not in st.session_state: st.session_state["item_key_suffix"] = 0
        k_suffix = st.session_state["form_key_suffix"]
        _flash_mostrar("romaneio")
        _flash_mostrar("romaneio_drive")
        i_suffix = st.session_state["item_key_suffix"]

        # Os cadastros já usam cache TTL; evitar overlay/modal em todo rerun
        # reduz o tempo percebido ao digitar quantidades e pesquisar itens.
        produtos_lista = carregar_produtos_cached()
        fornecedores_lista = carregar_fornecedores_cached()

        indice_produtos = _indice_busca_produtos(produtos_lista)
        prod_dict = indice_produtos["por_label"]
        prod_bar_dict = indice_produtos["barras_por_label"]
        prod_nomes_keys = indice_produtos["nomes_keys"]

        forn_por_nome = {}
        forn_nomes_keys = []
        for f in fornecedores_lista:
            nome_f = str(f[0] or "").strip()
            cod_f = str(f[1] or "").strip()
            if not nome_f:
                continue
            # O mesmo fornecedor pode atender várias lojas; nome+código identifica cada cadastro.
            opcao_forn = f"{nome_f} | Código: {cod_f or 'S/Código'}"
            forn_nomes_keys.append(opcao_forn)
            forn_por_nome[opcao_forn] = (nome_f, cod_f)

        if f"val_cod_forn_{k_suffix}" not in st.session_state: st.session_state[f"val_cod_forn_{k_suffix}"] = ""
        if f"val_sel_forn_{k_suffix}" not in st.session_state: st.session_state[f"val_sel_forn_{k_suffix}"] = ""

        def atualizar_por_select():
            s_selecionado = st.session_state.get(f"sel_forn_{k_suffix}", "")
            st.session_state[f"val_sel_forn_{k_suffix}"] = s_selecionado
            _, novo_cod = forn_por_nome.get(s_selecionado, ("", ""))
            st.session_state[f"val_cod_forn_{k_suffix}"] = novo_cod
            st.session_state[f"in_cod_forn_{k_suffix}"] = novo_cod

        with st.expander("1. Cabeçalho do Recebimento", expanded=True):
            col1, col2, col3 = st.columns([1, 1, 1])
            with col1:
                chave_num_rom = f"num_rom_auto_{k_suffix}"
                if not re.fullmatch(r"\d{6}", str(st.session_state.get(chave_num_rom, ""))):
                    st.session_state[chave_num_rom] = gerar_identificador_numerico_curto("romaneios")
                chave_widget_num_rom = f"num_rom_{k_suffix}"
                st.session_state[chave_widget_num_rom] = st.session_state[chave_num_rom]
                num_romaneio = st.text_input("Número do Romaneio", disabled=True, key=chave_widget_num_rom)
                tipo_operacao = st.selectbox("Tipo de Operação", ["", "Compra", "Bonificação", "Transferência", "Transferência/Bonificação", "Troca por Troca"], index=0, key=f"tipo_op_{k_suffix}", placeholder="")
            with col2:
                data_rec_val = seletor_data_unificado("Data do Recebimento", f"rec_{k_suffix}")
                data_rec_str = data_rec_val.strftime("%d/%m/%Y") if data_rec_val else ""

                if tipo_operacao in ["Transferência", "Transferência/Bonificação"]:
                    loja_origem = st.selectbox("Loja de Origem (Saiu)", ["", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"], index=0, placeholder="", key=f"loja_orig_{k_suffix}")
                    loja_destino = st.selectbox("Loja de Destino (Entrou)", ["", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"], index=0, placeholder="", key=f"loja_dest_{k_suffix}")
                    loja = f"{loja_origem} -> {loja_destino}"
                else:
                    loja_origem = ""
                    loja_destino = ""
                    lista_lojas_opc = ["", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
                    idx_loja_login = lista_lojas_opc.index(loja_atual_usuario) if loja_atual_usuario in lista_lojas_opc else 0
                    loja = st.selectbox("Loja", lista_lojas_opc, index=idx_loja_login, placeholder="", key=f"loja_{k_suffix}")
            with col3:
                _forn_query_key = f"forn_busca_{k_suffix}"
                _forn_result_key = f"forn_busca_resultado_{k_suffix}"

                def confirmar_busca_fornecedor():
                    consulta = str(st.session_state.get(_forn_query_key, "") or "").strip()
                    st.session_state[_forn_result_key] = consulta
                    st.session_state[f"val_sel_forn_{k_suffix}"] = ""
                    st.session_state[f"val_cod_forn_{k_suffix}"] = ""
                    st.session_state[f"sel_forn_{k_suffix}"] = ""

                st.text_input(
                    "Pesquisar fornecedor por código ou nome",
                    key=_forn_query_key,
                    placeholder="",
                    on_change=confirmar_busca_fornecedor,
                )
                _forn_query = str(st.session_state.get(_forn_result_key, "") or "").strip()
                _forn_query_norm = _forn_query.casefold()
                _forns_encontrados = []
                if _forn_query_norm:
                    if _forn_query_norm.isdigit():
                        _forns_encontrados = [
                            opcao for opcao in forn_nomes_keys
                            if forn_por_nome[opcao][1].strip() == _forn_query
                        ]
                    else:
                        _forns_encontrados = [
                            opcao for opcao in forn_nomes_keys
                            if _forn_query_norm in forn_por_nome[opcao][0].casefold()
                            or _forn_query_norm == forn_por_nome[opcao][1].casefold()
                        ]

                if _forn_query_norm and not _forns_encontrados:
                    st.info("Nenhum fornecedor encontrado para esse código ou nome.")
                _forn_atual = st.session_state.get(f"val_sel_forn_{k_suffix}", "")
                _forn_resultados_opcoes = [""] + _forns_encontrados
                _idx_forn = _forn_resultados_opcoes.index(_forn_atual) if _forn_atual in _forn_resultados_opcoes else 0
                if len(_forns_encontrados) == 1:
                    _forn_atual = _forns_encontrados[0]
                    st.session_state[f"val_sel_forn_{k_suffix}"] = _forn_atual
                    st.session_state[f"val_cod_forn_{k_suffix}"] = forn_por_nome[_forn_atual][1]
                    st.session_state[f"in_cod_forn_{k_suffix}"] = forn_por_nome[_forn_atual][1]
                    _idx_forn = 1
                fornecedor_sel = st.selectbox(
                    "Resultado da pesquisa",
                    options=_forn_resultados_opcoes,
                    index=_idx_forn,
                    format_func=lambda opcao: opcao,
                    key=f"sel_forn_{k_suffix}",
                    on_change=atualizar_por_select,
                )
                cod_fornecedor = st.session_state.get(f"val_cod_forn_{k_suffix}", "")

            col_tel1, col_tel2 = st.columns([2, 2])
            with col_tel1:
                tel_key = f"tel_input_{k_suffix}"
                if tel_key not in st.session_state: st.session_state[tel_key] = ""
                def formatar_tel():
                    val = st.session_state.get(tel_key, "")
                    raw = "".join(filter(str.isdigit, val))
                    if len(raw) > 11: raw = raw[:11]
                    fmt = ""
                    if len(raw) > 0: fmt += f"({raw[:2]}"
                    if len(raw) >= 3: fmt += f") {raw[2:7]}"
                    if len(raw) >= 8: fmt += f"-{raw[7:]}"
                    st.session_state[tel_key] = fmt
                tel_fornecedor = st.text_input("Telefone de Contato (Opcional)", placeholder="", key=tel_key, on_change=formatar_tel)
            with col_tel2:
                pag_a_vista = st.selectbox("Pagamento à Vista?", ["", "SIM", "NÃO"], index=0, placeholder="", key=f"pag_vista_{k_suffix}")
            
            fornecedor = forn_por_nome.get(fornecedor_sel, ("", ""))[0]
            data_pag_str = ""
            if pag_a_vista == "NÃO":
                data_pag_val = seletor_data_unificado("Data para Pagamento (Livre)", f"pag_{k_suffix}")
                data_pag_str = data_pag_val.strftime("%d/%m/%Y") if data_pag_val else ""
            conferente = st.text_input("Responsável Rec. Físico", value=user_info["nome"], disabled=True, key=f"conf_{k_suffix}")

        st.subheader("2. Itens do Recebimento")
        if "itens_romaneio" not in st.session_state: st.session_state["itens_romaneio"] = []

        col_p1, col_p2, col_p3, col_p4 = st.columns([2.5, 1.2, 1.2, 1.2])
        with col_p1:
            _barcode_key = f"rom_barcode_{k_suffix}_{i_suffix}"
            _prod_widget_key = f"prod_sel_{k_suffix}_{i_suffix}"
            _prod_col, _scan_col = st.columns([3, 2], vertical_alignment="bottom")
            with _prod_col:
                with st.form(key=f"rom_prod_search_form_{k_suffix}_{i_suffix}"):
                    _search_prod = st.text_input("Buscar produto por código ou descrição", key=f"rom_prod_search_{k_suffix}_{i_suffix}", placeholder="")
                    _search_prod_btn = st.form_submit_button("🔎 Pesquisar")
                if _search_prod_btn:
                    st.session_state[f"rom_prod_search_result_{k_suffix}_{i_suffix}"] = _search_prod.strip()
                _qprod = str(st.session_state.get(f"rom_prod_search_result_{k_suffix}_{i_suffix}", "")).strip().lower()
                _matches_rom = []
                if _qprod:
                    for _produto_encontrado in buscar_produtos_exatos(produtos_lista, _qprod):
                        _c_prod = _produto_encontrado[0] if _produto_encontrado[0] and str(_produto_encontrado[0]).strip() else "S/Cód"
                        _c_bar = _produto_encontrado[1] if _produto_encontrado[1] and str(_produto_encontrado[1]).strip() else "S/Barras"
                        _matches_rom.append(f"{_c_prod} | Barras: {_c_bar} | {_produto_encontrado[2]}")
                if len(_matches_rom) == 1:
                    st.session_state[_prod_widget_key] = _matches_rom[0]
                elif _prod_widget_key in st.session_state and st.session_state[_prod_widget_key] not in _matches_rom:
                    st.session_state[_prod_widget_key] = ""
                if _matches_rom:
                    prod_label_sel = st.selectbox("Resultados encontrados", options=[""] + _matches_rom, index=0, placeholder="", key=_prod_widget_key)
                elif _qprod:
                    st.info("Nenhum produto encontrado. Código interno e código de barras são pesquisados por correspondência exata.")
                    prod_label_sel = ""
                else:
                    prod_label_sel = ""
            with _scan_col:
                _scan_key_rom=f"rom_camera_scan_{k_suffix}_{i_suffix}"
                def _rom_camera_scan_change():
                    _scan_state=st.session_state.get(_scan_key_rom,{})
                    _scan_code=_scan_state.get("scanned","") if isinstance(_scan_state,dict) else getattr(_scan_state,"scanned","")
                    if _scan_code: st.session_state[f"rom_prod_search_result_{k_suffix}_{i_suffix}"]=str(_scan_code).strip()
                _scan_result_rom=_render_camera_barcode_scanner(_scan_key_rom,_rom_camera_scan_change)
                _scan_code_rom=getattr(_scan_result_rom,"scanned",None) if _scan_result_rom is not None else None
                if _scan_code_rom and str(st.session_state.get(f"rom_prod_search_result_{k_suffix}_{i_suffix}","")) != str(_scan_code_rom).strip():
                    st.session_state[f"rom_prod_search_result_{k_suffix}_{i_suffix}"]=str(_scan_code_rom).strip()
                    st.rerun()
            prod_nome_real = prod_dict[prod_label_sel][0] if prod_label_sel and prod_label_sel != "" and prod_dict else ""
            und_sel = prod_dict[prod_label_sel][1] if prod_label_sel and prod_label_sel != "" and prod_dict else "KG"
        with col_p2:
            qtd_str_input = st.text_input("Qtd / Peso", placeholder="", key=f"qtd_{k_suffix}_{i_suffix}")
        with col_p3:
            val_unit_str_input = st.text_input("Valor Unit. (R$)", placeholder="", key=f"vunit_{k_suffix}_{i_suffix}")
        with col_p4:
            st.write("")
            st.write("")
            if st.button("➕ Add", type="primary", key=f"btn_add_{k_suffix}_{i_suffix}"):
                qtd_input = parse_float_ptbr(qtd_str_input)
                val_unit_val = parse_float_ptbr(val_unit_str_input)
                if not prod_nome_real: st.warning("Selecione um produto antes de adicionar.")
                elif qtd_input <= 0: st.warning("Informe uma quantidade maior que zero.")
                else:
                    v_tot = float(qtd_input * val_unit_val)
                    st.session_state["itens_romaneio"].append({"produto": prod_nome_real, "quantidade": float(qtd_input), "unidade": und_sel, "valor_unitario": float(val_unit_val), "valor_total": float(v_tot)})
                    st.session_state["item_key_suffix"] += 1
                    st.rerun()

        if st.session_state["itens_romaneio"]:
            st.markdown("**Itens adicionados:**")
            dados_tabela = [{"Item": i, "Descrição do Produto": itm["produto"], "Qtd / Peso": fmt_ptbr(itm['quantidade'], 3), "UND": itm["unidade"], "Vl. Unit": f"R$ {fmt_ptbr(itm['valor_unitario'], 2)}", "Total": f"R$ {fmt_ptbr(itm['valor_total'], 2)}"} for i, itm in enumerate(st.session_state["itens_romaneio"], 1)]
            st.dataframe(pd.DataFrame(dados_tabela), use_container_width=True, hide_index=True)

            col_rem_labels, col_rem_btns = st.columns([3, 1])
            with col_rem_labels:
                item_para_remover = st.selectbox("Selecionar Item para Remover", options=range(1, len(st.session_state["itens_romaneio"]) + 1), format_func=lambda x: f"Item {x}: {st.session_state['itens_romaneio'][x-1]['produto']}", key=f"sel_rem_{k_suffix}")
            with col_rem_btns:
                st.write("")
                st.write("")
                if st.button("🗑️ Remover", key=f"btn_rem_esp_{k_suffix}", type="secondary"):
                    st.session_state["itens_romaneio"].pop(item_para_remover - 1)
                    st.rerun()

            total_geral_temp = sum(float(itm['valor_total']) for itm in st.session_state["itens_romaneio"])
            st.markdown(f"### **Total Geral: R$ {fmt_ptbr(total_geral_temp, 2)}**")

            if st.button("🗑️ Limpar Todos os Itens", type="secondary", key=f"btn_del_itens_{k_suffix}"):
                st.session_state["itens_romaneio"] = []
                st.rerun()

        st.subheader("3. Anexo de Foto da Mercadoria / Nota Fiscal")
        fotos_upload = st.file_uploader("Foto da Mercadoria / Nota Fiscal", type=["jpg", "jpeg", "png", "pdf"], accept_multiple_files=True, key=f"fotos_{k_suffix}")

        st.subheader("4. Informações Adicionais / Observações")
        observacoes_romaneio = st.text_area("Observações sobre a carga, qualidade ou divergências", placeholder="", key=f"obs_{k_suffix}")

        st.subheader("5. Assinatura Digital")
        col_ass1, col_ass2 = st.columns(2)
        with col_ass1:
            st.write("**Assinatura do Conferente**")
            canvas_conf = st_canvas(
                stroke_width=3, stroke_color="#000000", background_color="#FFFFFF",
                height=120, width=280, drawing_mode="freedraw", return_image_data=True, key=f"canv_conf_{k_suffix}"
            )
        with col_ass2:
            st.write("**Assinatura do Entregador / Fornecedor**")
            canvas_ent = st_canvas(
                stroke_width=3, stroke_color="#000000", background_color="#FFFFFF",
                height=120, width=280, drawing_mode="freedraw", return_image_data=True, key=f"canv_ent_{k_suffix}"
            )

        if st.button("✅ Salvar Romaneio", type="primary", key=f"btn_salvar_{k_suffix}"):
            num_rom_final = st.session_state[f"num_rom_auto_{k_suffix}"]
            forn_final = fornecedor if isinstance(fornecedor, str) else ""
            cod_forn_val = st.session_state[f"val_cod_forn_{k_suffix}"]
            if not forn_final.strip(): st.error("Selecione o fornecedor na lista cadastrada.")
            elif not data_rec_str: st.error("Informe uma Data do Recebimento válida no formato DD/MM/AAAA!")
            elif tipo_operacao in ["Transferência", "Transferência/Bonificação"] and (not loja_origem or not loja_destino): st.error("Selecione a Loja de Origem e a Loja de Destino!")
            elif tipo_operacao not in ["Transferência", "Transferência/Bonificação"] and not loja: st.error("Selecione a loja!")
            elif pag_a_vista == "NÃO" and not data_pag_str: st.error("A Data para Pagamento é obrigatória para compras a prazo!")
            elif not st.session_state["itens_romaneio"]: st.error("Adicione itens ao romaneio.")
            else:
                with spinner_supernova("Salvando romaneio no Supernova..."):
                    conn, db_type = get_db_connection()
                    try:
                        if not os.path.exists("uploads"): os.makedirs("uploads")
                        
                        path_ass_conf = ""
                        b64_conf_str = ""
                        if canvas_conf.image_data is not None:
                            img_c = Image.fromarray(canvas_conf.image_data.astype("uint8"))
                            path_ass_conf = os.path.join("uploads", f"ass_conf_{num_rom_final}.png")
                            img_c.save(path_ass_conf)
                            
                            buffered_c = io.BytesIO()
                            img_c.save(buffered_c, format="PNG")
                            b64_conf_str = base64.b64encode(buffered_c.getvalue()).decode("utf-8")

                        path_ass_ent = ""
                        b64_ent_str = ""
                        if canvas_ent.image_data is not None:
                            img_e = Image.fromarray(canvas_ent.image_data.astype("uint8"))
                            path_ass_ent = os.path.join("uploads", f"ass_ent_{num_rom_final}.png")
                            img_e.save(path_ass_ent)
                            
                            buffered_e = io.BytesIO()
                            img_e.save(buffered_e, format="PNG")
                            b64_ent_str = base64.b64encode(buffered_e.getvalue()).decode("utf-8")

                        caminho_foto_salva = ""
                        b64_foto_str = ""
                        if fotos_upload:
                            for f in fotos_upload:
                                path_f = os.path.join("uploads", f.name)
                                f_bytes = f.getbuffer()
                                with open(path_f, "wb") as f_out: f_out.write(f_bytes)
                                caminho_foto_salva = path_f
                                b64_foto_str = base64.b64encode(f_bytes).decode("utf-8")

                        cursor = conn.cursor()
                        if db_type == "postgres":
                            cursor.execute("""
                            INSERT INTO romaneios (numero_romaneio, loja, loja_origem, loja_destino,
                            data_recebimento, fornecedor, codigo_fornecedor, telefone_fornecedor, conferente, pagamento_a_vista,
                            data_pagamento, caminho_foto, assinatura_conferente, assinatura_entregador, status_nota, tipo_operacao,
                            observacoes, foto_b64, ass_conf_b64, ass_ent_b64)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
                            """, (num_rom_final, loja, loja_origem, loja_destino, data_rec_str, forn_final, cod_forn_val, tel_fornecedor, user_info["nome"], pag_a_vista, data_pag_str, caminho_foto_salva, path_ass_conf, path_ass_ent, 'Pendente', tipo_operacao, observacoes_romaneio, b64_foto_str, b64_conf_str, b64_ent_str))
                            romaneio_id = cursor.fetchone()[0]
                        else:
                            cursor.execute("""
                            INSERT INTO romaneios (numero_romaneio, loja, loja_origem, loja_destino,
                            data_recebimento, fornecedor, codigo_fornecedor, telefone_fornecedor, conferente, pagamento_a_vista,
                            data_pagamento, caminho_foto, assinatura_conferente, assinatura_entregador, status_nota, tipo_operacao,
                            observacoes, foto_b64, ass_conf_b64, ass_ent_b64)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """, (num_rom_final, loja, loja_origem, loja_destino, data_rec_str, forn_final, cod_forn_val, tel_fornecedor, user_info["nome"], pag_a_vista, data_pag_str, caminho_foto_salva, path_ass_conf, path_ass_ent, 'Pendente', tipo_operacao, observacoes_romaneio, b64_foto_str, b64_conf_str, b64_ent_str))
                            romaneio_id = cursor.lastrowid

                        itens_salvos_pdf = []
                        for itm in st.session_state["itens_romaneio"]:
                            q_val = float(itm["quantidade"])
                            v_u_val = float(itm["valor_unitario"])
                            v_t_val = float(itm["valor_total"])
                            r_id_val = int(romaneio_id) if db_type == "postgres" else romaneio_id
                            
                            if db_type == "postgres":
                                cursor.execute("INSERT INTO romaneio_itens (romaneio_id, produto, quantidade, unidade, valor_unitario, valor_total) VALUES (%s, %s, %s, %s, %s, %s)", (r_id_val, str(itm["produto"]), q_val, str(itm["unidade"]), v_u_val, v_t_val))
                            else:
                                cursor.execute("INSERT INTO romaneio_itens (romaneio_id, produto, quantidade, unidade, valor_unitario, valor_total) VALUES (?, ?, ?, ?, ?, ?)", (r_id_val, str(itm["produto"]), q_val, str(itm["unidade"]), v_u_val, v_t_val))
                            itens_salvos_pdf.append([None, itm["produto"], q_val, itm["unidade"], v_u_val, v_t_val])

                        conn.commit()
                        _carregar_romaneios_e_totais_cached.clear()
                        _limpar_cache_bi()

                        romaneio_dict_atual = {
                            "numero_romaneio": num_rom_final, "data_recebimento": data_rec_str,
                            "fornecedor": forn_final, "codigo_fornecedor": cod_forn_val,
                            "telefone_fornecedor": tel_fornecedor, "loja": loja,
                            "loja_origem": loja_origem, "loja_destino": loja_destino,
                            "conferente": user_info["nome"], "pagamento_a_vista": pag_a_vista,
                            "data_pagamento": data_pag_str, "tipo_operacao": tipo_operacao,
                            "observacoes": observacoes_romaneio,
                            "ass_conf_b64": b64_conf_str, "ass_ent_b64": b64_ent_str
                        }

                        disparar_notificacao_sistema(romaneio_dict_atual, st.session_state["itens_romaneio"])

                        links_anexos_drive_rom = []
                        erros_anexos_drive_rom = []
                        for indice_anexo_rom, arquivo_anexo_rom in enumerate(fotos_upload or [], start=1):
                            dados_anexo_rom = arquivo_anexo_rom.getvalue()
                            nome_anexo_rom = f"Romaneio_{num_rom_final}_{indice_anexo_rom}_{arquivo_anexo_rom.name}"
                            link_anexo_rom, erro_anexo_rom = enviar_anexo_google_drive(
                                nome_anexo_rom, dados_anexo_rom, getattr(arquivo_anexo_rom, "type", None)
                            )
                            if link_anexo_rom:
                                links_anexos_drive_rom.append(f"Anexo {indice_anexo_rom}: {link_anexo_rom}")
                            elif erro_anexo_rom:
                                erros_anexos_drive_rom.append(erro_anexo_rom)

                        pdf_buffer_novo = gerar_pdf_romaneio(romaneio_dict_atual, itens_salvos_pdf)
                        link_pdf_romaneio, erro_pdf_romaneio = enviar_anexo_google_drive(
                            f"Romaneio_{num_rom_final}.pdf",
                            pdf_buffer_novo.getvalue(),
                            "application/pdf",
                        )
                        if link_pdf_romaneio:
                            links_anexos_drive_rom.append(f"Romaneio PDF: {link_pdf_romaneio}")
                        elif erro_pdf_romaneio:
                            erros_anexos_drive_rom.append(erro_pdf_romaneio)

                        itens_romaneio_chat = st.session_state["itens_romaneio"]
                        primeiro_item_chat = itens_romaneio_chat[0].get("produto", "Diversos") if itens_romaneio_chat else "Diversos"
                        mensagem_romaneio_chat = (
                            "📋 *NOVO ROMANEIO CADASTRADO*\n"
                            f"Número: {num_rom_final}\n"
                            f"Operação: {tipo_operacao}\n"
                            f"Loja: {loja or loja_destino or 'Não informada'}\n"
                            f"Fornecedor: {forn_final}\n"
                            f"Conferente: {user_info['nome']}\n"
                            f"Cadastrado por: {user_info['nome']}\n"
                            f"Data de recebimento: {data_rec_str}\n"
                            f"Itens: {len(itens_romaneio_chat)}\n"
                            f"Primeiro item: {rotulo_produto_chat(primeiro_item_chat)}"
                        )
                        if links_anexos_drive_rom:
                            mensagem_romaneio_chat += "\n\n📎 Anexos da operação no Drive:\n" + "\n".join(links_anexos_drive_rom)
                        chat_romaneio_enviado = enviar_notificacao_google_chat(mensagem_romaneio_chat, thread_key=_thread_key_google_chat("romaneio", num_rom_final))

                        st.session_state["ultimo_pdf_bytes"] = pdf_buffer_novo.getvalue()
                        st.session_state["ultimo_num_romaneio"] = num_rom_final
                        st.session_state["itens_romaneio"] = []
                        st.session_state["form_key_suffix"] += 1
                        st.session_state["item_key_suffix"] = 0
                        status_chat_rom = " Google Chat notificado." if chat_romaneio_enviado else " (Google Chat não notificado; confira os Secrets)."
                        _flash_guardar("romaneio", "success", f"Romaneio {num_rom_final} gerado e salvo com sucesso!" + status_chat_rom)
                        if erros_anexos_drive_rom:
                            _flash_guardar("romaneio_drive", "warning", "Romaneio salvo, mas um ou mais anexos não foram enviados ao Drive. Confira os Logs e a configuração do Google Drive.")
                        st.rerun()
                    except Exception as e:
                        conn.rollback()
                        st.error(f"Erro ao salvar romaneio: {e}")
                    finally:
                        conn.close()

        if "ultimo_pdf_bytes" in st.session_state and "ultimo_num_romaneio" in st.session_state:
            st.markdown("---")
            st.success(f"📄 Romaneio **{st.session_state['ultimo_num_romaneio']}** pronto para download!")
            st.download_button(
                label=f"📥 Descarregar PDF - {st.session_state['ultimo_num_romaneio']}",
                data=st.session_state["ultimo_pdf_bytes"],
                file_name=f"{st.session_state['ultimo_num_romaneio']}.pdf",
                mime="application/pdf", type="primary"
            )

    elif menu == "Consultar Romaneios":
        st.title("🗂️ Consultar & Gerenciar Romaneios de Recebimento")
        with spinner_supernova("Carregando romaneios..."):
            df_rom, df_all_itens = _carregar_romaneios_e_totais_cached()
            df_rom = df_rom.copy()
            df_all_itens = df_all_itens.copy()

        if df_rom.empty:
            st.info("Nenhum romaneio registrado no sistema.")
        else:
            if not df_all_itens.empty:
                df_rom = df_rom.merge(df_all_itens, left_on="id", right_on="romaneio_id", how="left")
                df_rom["valor_total_rom"] = df_rom["valor_total_rom"].fillna(0.0)
            else:
                df_rom["valor_total_rom"] = 0.0

            lista_lojas_sistema = ["LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
            if not is_admin and loja_atual_usuario in lista_lojas_sistema:
                lojas_para_exibir = [loja_atual_usuario]
            else:
                lojas_para_exibir = lista_lojas_sistema

            nomes_abas_lojas = []
            for l in lojas_para_exibir:
                df_l_check = df_rom[
                    df_rom["loja"].str.contains(l, case=False, na=False) |
                    df_rom.get("loja_destino", pd.Series(dtype=str)).str.contains(l, case=False, na=False)
                ]
                tem_pendente_loja = not df_l_check[df_l_check["status_nota"].str.strip().str.lower() == "pendente"].empty
                prefixo_sino = "🔔 " if tem_pendente_loja else ""
                nomes_abas_lojas.append(f"{prefixo_sino}🏪 {l}")

            loja_nome = st.selectbox(
                "📁 Selecione a loja para consultar",
                options=lojas_para_exibir,
                format_func=lambda loja: nomes_abas_lojas[lojas_para_exibir.index(loja)],
                key="consulta_romaneios_loja_ativa"
            )
            if True:
                    st.markdown(f"### 📋 Romaneios - {loja_nome}")
                    df_loja_atual = df_rom[
                        df_rom["loja"].str.contains(loja_nome, case=False, na=False) |
                        df_rom.get("loja_destino", pd.Series(dtype=str)).str.contains(loja_nome, case=False, na=False)
                    ].copy()

                    if df_loja_atual.empty:
                        st.info(f"Nenhum romaneio registrado para a {loja_nome}.")
                    else:
                        # Consulta específica de Troca por Troca fica no menu de tratativas.
                        df_loja_atual = df_loja_atual[df_loja_atual["tipo_operacao"].str.strip().str.lower() != "troca por troca"].copy()
                        tipos_operacao_map = {
                            "📋 TODOS OS TIPOS": "TODOS OS TIPOS",
                            "🛒 Compra": "Compra",
                            "🎁 Bonificação": "Bonificação",
                            "🚚 Transferência": "Transferência",
                            "📦 Transferência/Bonificação": "Transferência/Bonificação"
                        }
                        
                        nomes_abas_tipos = []
                        for label_tp, tipo_val in tipos_operacao_map.items():
                            if tipo_val == "TODOS OS TIPOS":
                                df_tp_check = df_loja_atual.copy()
                            else:
                                if tipo_val == "Transferência":
                                    df_tp_check = df_loja_atual[df_loja_atual["tipo_operacao"].str.strip().str.lower() == "transferência"]
                                elif tipo_val == "Bonificação":
                                    df_tp_check = df_loja_atual[df_loja_atual["tipo_operacao"].str.strip().str.lower() == "bonificação"]
                                else:
                                    df_tp_check = df_loja_atual[df_loja_atual["tipo_operacao"].str.contains(tipo_val, case=False, na=False)]
                            
                            tem_pendente_tp = not df_tp_check[df_tp_check["status_nota"].str.strip().str.lower() == "pendente"].empty
                            sino_tp = "🔔 " if tem_pendente_tp else ""
                            nomes_abas_tipos.append(f"{sino_tp}{label_tp}")

                        label_aba_sel = st.selectbox(
                            "📂 Categoria de romaneio",
                            options=nomes_abas_tipos,
                            key=f"consulta_romaneios_categoria_{loja_nome}"
                        )
                        tipo_op_val = list(tipos_operacao_map.values())[nomes_abas_tipos.index(label_aba_sel)]
                        if True:
                                if tipo_op_val == "TODOS OS TIPOS":
                                    df_tipo_atual = df_loja_atual.copy()
                                else:
                                    if tipo_op_val == "Transferência":
                                        df_tipo_atual = df_loja_atual[df_loja_atual["tipo_operacao"].str.strip().str.lower() == "transferência"].copy()
                                    elif tipo_op_val == "Bonificação":
                                        df_tipo_atual = df_loja_atual[df_loja_atual["tipo_operacao"].str.strip().str.lower() == "bonificação"].copy()
                                    else:
                                        df_tipo_atual = df_loja_atual[df_loja_atual["tipo_operacao"].str.contains(tipo_op_val, case=False, na=False)].copy()

                                if df_tipo_atual.empty:
                                    st.markdown(f"<p style='color: #9aa0a6; font-style: italic; padding: 10px;'>Nenhum romaneio encontrado na categoria '{tipo_op_val}'.</p>", unsafe_allow_html=True)
                                else:
                                    st.markdown(f"**Total de registros em '{tipo_op_val}':** {len(df_tipo_atual)}")
                                    df_planilha = df_tipo_atual.copy()
                                    df_planilha["Anexo"] = df_planilha.apply(lambda r: "📎 Disponível" if ((r.get("caminho_foto") and os.path.exists(str(r["caminho_foto"]))) or bool(r.get("tem_anexo"))) else "Sem Anexo", axis=1)
                                    df_planilha["Valor Total"] = df_planilha["valor_total_rom"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")

                                    df_planilha_show = df_planilha.rename(columns={
                                        "numero_romaneio": "N° Romaneio", "tipo_operacao": "Tipo Operação",
                                        "loja": "Loja", "data_recebimento": "Data Recebimento",
                                        "fornecedor": "Fornecedor", "conferente": "Conferente", "status_nota": "Status Atual"
                                    })
                                    cols_view = df_planilha_show[["N° Romaneio", "Tipo Operação", "Loja", "Data Recebimento", "Fornecedor", "Conferente", "Valor Total", "Status Atual", "Anexo"]]
                                    cols_view.index = range(1, len(cols_view) + 1)
                                    st.dataframe(cols_view, use_container_width=True, height=280)

                                    st.markdown("---")
                                    st.subheader("⚙️ Gerenciador de Romaneio: Visualizar Anexo, Atualizar Status e Editar (Admin)")
                                    opcoes_rom_gerenciar = [(row["id"], f"Romaneio {row['numero_romaneio']} | Status: {row.get('status_nota','Pendente')} | Fornecedor: {row['fornecedor'] or 'N/A'} | Data: {row['data_recebimento']}") for _, row in df_tipo_atual.iterrows()]
                                    chave_tab = f"{loja_nome}_{tipo_op_val}".replace(" ", "_").replace("/", "_")
                                    rom_sel_tuple = st.selectbox(
                                        "Selecione o Romaneio na Planilha para Ações",
                                        options=opcoes_rom_gerenciar,
                                        format_func=lambda x: x[1],
                                        key=f"sel_rom_planilha_{chave_tab}"
                                    )
                                    if rom_sel_tuple:
                                        id_rom_sel = rom_sel_tuple[0]
                                        row_sel = df_tipo_atual[df_tipo_atual["id"] == id_rom_sel].iloc[0]
                                        chv_elem = f"{chave_tab}_{id_rom_sel}"

                                        col_anx, col_st, col_pdf_act = st.columns([2, 2.5, 2.5])
                                        with col_anx:
                                            st.markdown("**📎 Coluna de Anexo**")
                                            cam_foto = row_sel.get('caminho_foto', '')
                                            if cam_foto or row_sel.get('foto_b64'):
                                                if st.button("🖼️ Visualizar Nota / Anexo", key=f"btn_ver_anx_grid_{chv_elem}", type="primary"):
                                                    with spinner_supernova("Carregando anexo..."):
                                                        conn_b64, _ = get_db_connection()
                                                        try:
                                                            cur_b64 = conn_b64.cursor()
                                                            cur_b64.execute("SELECT foto_b64 FROM romaneios WHERE id = %s" if HAS_POSTGRES else "SELECT foto_b64 FROM romaneios WHERE id = ?", (id_rom_sel,))
                                                            res_b64 = cur_b64.fetchone()
                                                        finally:
                                                            conn_b64.close()
                                                        exibir_foto_modal(cam_foto, res_b64[0] if res_b64 else row_sel.get('foto_b64'))
                                            else:
                                                st.info("Sem anexo anexado.")

                                        with col_st:
                                            st.markdown("**📌 Coluna de Mudança de Status**")
                                            opcoes_status_rom = ["Pendente", "Nota Emitida", "Trocado", "Lançado"]
                                            st_atual = row_sel.get("status_nota", "Pendente")
                                            idx_st_padr = opcoes_status_rom.index(st_atual) if st_atual in opcoes_status_rom else 0
                                            col_sel_s, col_btn_s = st.columns([1.8, 1.2])
                                            with col_sel_s:
                                                novo_st_sel = st.selectbox("Status", opcoes_status_rom, index=idx_st_padr, key=f"sel_st_grid_{chv_elem}", label_visibility="collapsed")
                                            with col_btn_s:
                                                if st.button("💾 Salvar Status", key=f"btn_st_grid_{chv_elem}"):
                                                    with spinner_supernova("Atualizando status..."):
                                                        conn_st, db_t_st = get_db_connection()
                                                        try:
                                                            cur_st = conn_st.cursor()
                                                            r_id_st = int(id_rom_sel) if db_t_st == "postgres" else id_rom_sel
                                                            cur_st.execute(
                                                                "UPDATE romaneios SET status_nota = %s WHERE id = %s" if db_t_st == "postgres" else "UPDATE romaneios SET status_nota = ? WHERE id = ?",
                                                                (str(novo_st_sel), r_id_st)
                                                            )
                                                            conn_st.commit()
                                                            _status_rom_ant=str(row_sel.get("status_nota") or "Pendente")
                                                            if str(novo_st_sel)!=_status_rom_ant:
                                                                _thread_ref_rom=str(row_sel.get("numero_romaneio") or "").strip()
                                                                _thread_key_rom=_thread_key_google_chat("romaneio", _thread_ref_rom)
                                                                _msg_rom_status=("📋 ATUALIZAÇÃO DO ROMANEIO RELACIONADO À TRATATIVA\n"
                                                                    +f"Romaneio: {_thread_ref_rom}\nFornecedor: {row_sel.get('fornecedor') or 'N/A'}\n"
                                                                    +f"Status anterior: {_status_rom_ant}\nNovo status: {novo_st_sel}\n"
                                                                    +f"Data da atualização: {datetime.now(ZoneInfo('America/Manaus')).strftime('%d/%m/%Y %H:%M:%S')}\n"
                                                                    +f"Atualizado por: {user_info['nome']}")
                                                                _chat_rom_ok=enviar_notificacao_google_chat(_msg_rom_status,thread_key=_thread_key_rom)
                                                            else:
                                                                _chat_rom_ok=True
                                                            _carregar_romaneios_e_totais_cached.clear()
                                                            _limpar_cache_bi()
                                                            if _chat_rom_ok: st.success("Status atualizado com sucesso e aviso incluído na conversa do romaneio.")
                                                            else: st.warning("Status atualizado, mas o Google Chat não confirmou o aviso. Confira os Logs/Secrets.")
                                                            st.rerun()
                                                        except Exception as e:
                                                            conn_st.rollback()
                                                            st.error(f"Erro ao salvar status: {e}")
                                                        finally:
                                                            conn_st.close()

                                        with col_pdf_act:
                                            st.markdown("**📄 Relatório PDF / Exclusão**")
                                            conn_i, db_t_i = get_db_connection()
                                            try:
                                                r_id_i = int(id_rom_sel) if db_t_i == "postgres" else id_rom_sel
                                                df_itens_r = pd.read_sql_query("SELECT produto, quantidade, unidade, valor_unitario, valor_total FROM romaneio_itens WHERE romaneio_id = %s" if db_t_i == "postgres" else "SELECT produto, quantidade, unidade, valor_unitario, valor_total FROM romaneio_itens WHERE romaneio_id = ?", conn_i, params=(r_id_i,))
                                                _cur_sig_rom = conn_i.cursor()
                                                _cur_sig_rom.execute("SELECT ass_conf_b64, ass_ent_b64 FROM romaneios WHERE id = %s" if db_t_i == "postgres" else "SELECT ass_conf_b64, ass_ent_b64 FROM romaneios WHERE id = ?", (r_id_i,))
                                                _assinaturas_rom = _cur_sig_rom.fetchone()
                                            finally:
                                                conn_i.close()

                                            _dados_pdf_rom = row_sel.to_dict()
                                            if _assinaturas_rom:
                                                _dados_pdf_rom["ass_conf_b64"] = _assinaturas_rom[0]
                                                _dados_pdf_rom["ass_ent_b64"] = _assinaturas_rom[1]
                                            pdf_buf = gerar_pdf_romaneio(_dados_pdf_rom, [(None, r['produto'], r['quantidade'], r['unidade'], r['valor_unitario'], r['valor_total']) for _, r in df_itens_r.iterrows()])
                                            col_dl_p, col_del_p = st.columns([2, 1])
                                            with col_dl_p:
                                                st.download_button(
                                                    label="📥 Baixar PDF", data=pdf_buf,
                                                    file_name=f"{row_sel['numero_romaneio']}.pdf", mime="application/pdf", key=f"btn_pdf_grid_{chv_elem}"
                                                )
                                            with col_del_p:
                                                if is_admin:
                                                    if st.button("🗑️", key=f"btn_del_grid_{chv_elem}", help="Excluir Romaneio", type="secondary"):
                                                        with spinner_supernova("Excluindo romaneio..."):
                                                            conn_del, db_t_del = get_db_connection()
                                                            try:
                                                                cur_del = conn_del.cursor()
                                                                r_id_del = int(id_rom_sel) if db_t_del == "postgres" else id_rom_sel
                                                                cur_del.execute("DELETE FROM romaneio_itens WHERE romaneio_id = %s" if db_t_del == "postgres" else "DELETE FROM romaneio_itens WHERE romaneio_id = ?", (r_id_del,))
                                                                cur_del.execute("DELETE FROM romaneios WHERE id = %s" if db_t_del == "postgres" else "DELETE FROM romaneios WHERE id = ?", (r_id_del,))
                                                                conn_del.commit()
                                                                _carregar_romaneios_e_totais_cached.clear()
                                                                _limpar_cache_bi()
                                                                st.success("Excluído com sucesso!")
                                                                st.rerun()
                                                            except Exception as e:
                                                                conn_del.rollback()
                                                                st.error(f"Erro: {e}")
                                                            finally:
                                                                conn_del.close()

                                        with st.expander(f"📋 Ver Itens Cadastrados no Romaneio {row_sel['numero_romaneio']}", expanded=False):
                                            if not df_itens_r.empty:
                                                df_itens_show = df_itens_r.copy()
                                                df_itens_show['Qtd / Peso'] = df_itens_show['quantidade'].apply(lambda x: fmt_ptbr(x, 3))
                                                df_itens_show['Vl. Unit'] = df_itens_show['valor_unitario'].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                                                df_itens_show['Total'] = df_itens_show['valor_total'].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                                                st.dataframe(df_itens_show[['produto', 'Qtd / Peso', 'unidade', 'Vl. Unit', 'Total']], use_container_width=True, hide_index=True)
                                            else:
                                                st.info("Nenhum item vinculado a este romaneio.")

                                        if is_admin:
                                            with st.expander(f"✏️ Editar Romaneio {row_sel['numero_romaneio']} (Apenas Administrador)", expanded=False):
                                                with st.form(f"form_edicao_romaneio_admin_{chv_elem}", enter_to_submit=False):
                                                    st.markdown(f"**Edição dos Dados do Romaneio {row_sel['numero_romaneio']}**")
                                                    col_ed_r1, col_ed_r2, col_ed_r3 = st.columns(3)
                                                    with col_ed_r1:
                                                        novo_forn_ed = st.text_input("Fornecedor", value=row_sel["fornecedor"] or "")
                                                        novo_cod_forn_ed = st.text_input("Cód. Fornecedor", value=row_sel["codigo_fornecedor"] or "")
                                                    with col_ed_r2:
                                                        novo_tel_ed = st.text_input("Telefone Fornecedor", value=row_sel["telefone_fornecedor"] or "")
                                                        novo_tipo_op_ed = st.selectbox("Tipo Operação", ["Compra", "Bonificação", "Transferência", "Transferência/Bonificação", "Troca por Troca"], index=(["Compra", "Bonificação", "Transferência", "Transferência/Bonificação", "Troca por Troca"].index(row_sel["tipo_operacao"]) if row_sel["tipo_operacao"] in ["Compra", "Bonificação", "Transferência", "Transferência/Bonificação", "Troca por Troca"] else 0))
                                                    with col_ed_r3:
                                                        novo_pag_v_ed = st.selectbox("Pagamento à Vista?", ["SIM", "NÃO"], index=(0 if row_sel["pagamento_a_vista"] == "SIM" else 1))
                                                        nova_dt_pag_ed = st.text_input("Data Pagamento", value=row_sel["data_pagamento"] or "")
                                                    novas_obs_ed = st.text_area("Observações", value=row_sel["observacoes"] or "")
                                                    novo_anexo_rom_up = st.file_uploader("Substituir Nota / Anexo (Opcional)", type=["pdf", "png", "jpg", "jpeg"], key=f"up_edit_rom_{chv_elem}")
                                                    btn_salvar_ed_rom = st.form_submit_button("💾 Salvar Alterações do Romaneio", type="primary")

                                                    if btn_salvar_ed_rom:
                                                        with spinner_supernova("Salvando alterações do romaneio..."):
                                                            conn_urom, db_turom = get_db_connection()
                                                            try:
                                                                path_foto_ed = row_sel.get("caminho_foto", "")
                                                                b64_foto_ed = row_sel.get("foto_b64", "")
                                                                b_up_rom = None
                                                                if novo_anexo_rom_up:
                                                                    if not os.path.exists("uploads"): os.makedirs("uploads")
                                                                    path_foto_ed = os.path.join("uploads", f"ROM_EDIT_{row_sel['numero_romaneio']}_{novo_anexo_rom_up.name}")
                                                                    b_up_rom = novo_anexo_rom_up.getbuffer()
                                                                    with open(path_foto_ed, "wb") as f_out: f_out.write(b_up_rom)
                                                                    b64_foto_ed = base64.b64encode(b_up_rom).decode("utf-8")

                                                                cur_urom = conn_urom.cursor()
                                                                r_id_urom = int(id_rom_sel) if db_turom == "postgres" else id_rom_sel
                                                                if novo_anexo_rom_up:
                                                                    cur_urom.execute(
                                                                        "UPDATE romaneios SET fornecedor = %s, codigo_fornecedor = %s, telefone_fornecedor = %s, tipo_operacao = %s, pagamento_a_vista = %s, data_pagamento = %s, observacoes = %s, caminho_foto = %s, foto_b64 = %s WHERE id = %s" if db_turom == "postgres" else "UPDATE romaneios SET fornecedor = ?, codigo_fornecedor = ?, telefone_fornecedor = ?, tipo_operacao = ?, pagamento_a_vista = ?, data_pagamento = ?, observacoes = ?, caminho_foto = ?, foto_b64 = ? WHERE id = ?",
                                                                        (novo_forn_ed.strip(), novo_cod_forn_ed.strip(), novo_tel_ed.strip(), novo_tipo_op_ed, novo_pag_v_ed, nova_dt_pag_ed.strip(), novas_obs_ed.strip(), path_foto_ed, b64_foto_ed, r_id_urom)
                                                                    )
                                                                else:
                                                                    cur_urom.execute(
                                                                        "UPDATE romaneios SET fornecedor = %s, codigo_fornecedor = %s, telefone_fornecedor = %s, tipo_operacao = %s, pagamento_a_vista = %s, data_pagamento = %s, observacoes = %s WHERE id = %s" if db_turom == "postgres" else "UPDATE romaneios SET fornecedor = ?, codigo_fornecedor = ?, telefone_fornecedor = ?, tipo_operacao = ?, pagamento_a_vista = ?, data_pagamento = ?, observacoes = ? WHERE id = ?",
                                                                        (novo_forn_ed.strip(), novo_cod_forn_ed.strip(), novo_tel_ed.strip(), novo_tipo_op_ed, novo_pag_v_ed, nova_dt_pag_ed.strip(), novas_obs_ed.strip(), r_id_urom)
                                                                    )
                                                                conn_urom.commit()
                                                                _carregar_romaneios_e_totais_cached.clear()
                                                                _limpar_cache_bi()
                                                                link_anexo_rom_edit = None
                                                                erro_anexo_rom_edit = None
                                                                if novo_anexo_rom_up and b_up_rom:
                                                                    link_anexo_rom_edit, erro_anexo_rom_edit = enviar_anexo_google_drive(
                                                                        f"Romaneio_EDIT_{row_sel['numero_romaneio']}_{novo_anexo_rom_up.name}",
                                                                        b_up_rom,
                                                                        getattr(novo_anexo_rom_up, "type", None),
                                                                    )
                                                                _msg_rom_editado = (
                                                                    "✏️ *ROMANEIO ATUALIZADO*\n"
                                                                    f"Romaneio: {row_sel['numero_romaneio']}\n"
                                                                    f"Fornecedor: {novo_forn_ed.strip()}\n"
                                                                    f"Atualizado por: {user_info['nome']}"
                                                                )
                                                                if link_anexo_rom_edit:
                                                                    _msg_rom_editado += f"\n\n📎 Novo anexo no Drive: {link_anexo_rom_edit}"
                                                                _chat_rom_edit_ok = enviar_notificacao_google_chat(
                                                                    _msg_rom_editado,
                                                                    thread_key=_thread_key_google_chat("romaneio", str(row_sel["numero_romaneio"]).strip()),
                                                                )
                                                                if _chat_rom_edit_ok:
                                                                    st.success("Romaneio atualizado e aviso enviado ao Google Chat oficial.")
                                                                else:
                                                                    st.warning("Romaneio atualizado, mas o Google Chat oficial não confirmou o envio.")
                                                                if erro_anexo_rom_edit:
                                                                    st.warning("O anexo novo foi salvo no registro, mas não foi enviado ao Drive.")
                                                                st.rerun()
                                                            except Exception as e:
                                                                conn_urom.rollback()
                                                                st.error(f"Erro ao editar romaneio: {e}")
                                                            finally:
                                                                conn_urom.close()

    elif menu == "Controle de Bonificação":
        with spinner_supernova("Carregando bonificações..."):
            st.title("🎁 Controle de Bonificação Hortifrúti")

        if "bonf_form_suf" not in st.session_state:
            st.session_state["bonf_form_suf"] = 0
        bf_suf = st.session_state["bonf_form_suf"]
        _flash_mostrar("bonificacao")

        with st.expander("➕ Cadastrar Nova Bonificação", expanded=False):
            chave_prod_bonf = f"bonf_prod_{bf_suf}"
            chave_busca_prod_bonf = f"bonf_prod_busca_{bf_suf}"
            chave_resultados_prod_bonf = f"bonf_prod_resultados_{bf_suf}"
            st.session_state.setdefault(chave_prod_bonf, [])
            st.session_state.setdefault(chave_resultados_prod_bonf, [])
            with st.form(f"form_busca_prod_bonf_{bf_suf}", enter_to_submit=True):
                st.text_input(
                    "Pesquisar produto por código, barras ou nome",
                    key=chave_busca_prod_bonf,
                    placeholder="Digite o código ou parte do nome",
                )
                st.form_submit_button(
                    "🔎 Pesquisar produto",
                    on_click=_buscar_produto_selecao_callback,
                    args=(
                        chave_busca_prod_bonf,
                        chave_resultados_prod_bonf,
                        chave_prod_bonf,
                        "bonificacao",
                    ),
                )

            resultados_prod_bonf = st.session_state[chave_resultados_prod_bonf]
            produto_bonf_ja_selecionado = (
                len(resultados_prod_bonf) == 1
                and st.session_state.get(chave_busca_prod_bonf) == (
                    f"{resultados_prod_bonf[0][0] or 'S/Cód'} | "
                    f"Barras: {resultados_prod_bonf[0][1] or 'S/Barras'} | "
                    f"{resultados_prod_bonf[0][2]}"
                )
            )
            if resultados_prod_bonf and not produto_bonf_ja_selecionado:
                st.caption("Mais de um produto encontrado. Escolha um para preencher a pesquisa:")
                for indice_resultado_bonf, produto_resultado_bonf in enumerate(resultados_prod_bonf):
                    c_prod_bonf = produto_resultado_bonf[0] or "S/Cód"
                    c_bar_bonf = produto_resultado_bonf[1] or "S/Barras"
                    rotulo_prod_bonf = f"{c_prod_bonf} | Barras: {c_bar_bonf} | {produto_resultado_bonf[2]}"
                    st.button(
                        rotulo_prod_bonf,
                        key=f"btn_add_prod_bonf_{bf_suf}_{indice_resultado_bonf}",
                        on_click=_selecionar_produto_busca,
                        args=(
                            produto_resultado_bonf,
                            chave_busca_prod_bonf,
                            chave_resultados_prod_bonf,
                            chave_prod_bonf,
                            "bonificacao",
                        ),
                    )
            elif not resultados_prod_bonf and st.session_state.get(chave_busca_prod_bonf, "").strip():
                st.info("Nenhum produto encontrado. A busca numérica procura código interno ou código de barras exatos.")

            prod_bonf = st.session_state[chave_prod_bonf]
            if prod_bonf:
                st.caption("Produtos selecionados:")
                for indice_prod_bonf, produto_bonf in enumerate(prod_bonf):
                    col_prod_bonf, col_remover_prod_bonf = st.columns([5, 1])
                    col_prod_bonf.write(produto_bonf)
                    if col_remover_prod_bonf.button(
                        "Remover",
                        key=f"btn_remover_prod_bonf_{bf_suf}_{indice_prod_bonf}",
                    ):
                        st.session_state[chave_prod_bonf] = [
                            item for indice, item in enumerate(prod_bonf)
                            if indice != indice_prod_bonf
                        ]
                        st.rerun()

            with st.form(f"form_cad_bonificacao_{bf_suf}", clear_on_submit=False, enter_to_submit=False):
                col_b1, col_b2, col_b3 = st.columns([1.5, 1.5, 1.5])
                with col_b1:
                    num_nota_bonf = st.text_input("N° Nota Fiscal", placeholder="", key=f"bonf_nota_{bf_suf}")
                    lista_lojas_cad_b = ["", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
                    idx_l_cad_b = lista_lojas_cad_b.index(loja_atual_usuario) if loja_atual_usuario in lista_lojas_cad_b else 0
                    loja_bonf = st.selectbox("Loja", lista_lojas_cad_b, index=idx_l_cad_b, placeholder="", key=f"loja_bonf_sel_{bf_suf}")
                with col_b2:
                    valor_bonf_str = st.text_input("Valor da Bonificação (R$)", placeholder="", key=f"bonf_val_{bf_suf}")
                    tipo_bonf_sel = st.selectbox("Tipo de Bonificação", ["", "Bonificação", "Transferência de Bonificação"], index=0, placeholder="", key=f"tipo_bonf_input_sel_{bf_suf}")
                with col_b3:
                    anexo_bonf = st.file_uploader("Anexar NF (PDF ou Imagem)", type=["pdf", "png", "jpg", "jpeg"], key=f"bonf_anx_{bf_suf}")

                col_dt1, col_dt2, col_dt3 = st.columns([1.5, 1.5, 1.5])
                with col_dt1: status_bonf = st.selectbox("STATUS", ["", "Disponível", "Parcialmente Utilizada", "Totalmente Utilizada"], index=0, placeholder="", key=f"bonf_st_{bf_suf}")
                with col_dt2: 
                    data_entrada_manual = seletor_data_unificado("Data de Entrada (Livre)", f"cad_bonf_dt_{bf_suf}", dentro_de_form=True)
                with col_dt3:
                    hora_auto = datetime.now(ZoneInfo("America/Manaus")).strftime('%H:%M:%S')
                    st.text_input("Hora de Entrada", value=hora_auto, disabled=True, key=f"bonf_hr_{bf_suf}")

                dt_entrada_str = f"{data_entrada_manual.strftime('%d/%m/%Y')} {hora_auto}" if data_entrada_manual else ""
                if st.form_submit_button("✅ Salvar Bonificação", type="primary"):
                    valor_bonf_val = None
                    erro_valor_bonf = False
                    if str(valor_bonf_str or "").strip():
                        try:
                            valor_bonf_val = parse_float_ptbr(valor_bonf_str)
                        except Exception:
                            erro_valor_bonf = True

                    if not num_nota_bonf.strip() or not loja_bonf or not prod_bonf or not status_bonf or not tipo_bonf_sel or not data_entrada_manual:
                        st.error("Preencha os campos obrigatórios. Selecione pelo menos um produto; o anexo continua opcional.")
                    elif erro_valor_bonf:
                        st.error("Informe um valor de bonificação válido.")
                    elif valor_bonf_val is None:
                        st.error("O valor da bonificação é obrigatório.")
                    elif valor_bonf_val <= 0:
                        st.error("O valor da bonificação deve ser maior que zero.")
                    else:
                        produtos_bonf_texto = "; ".join(prod_bonf)
                        produtos_bonf_chat = "\n".join(f"• {rotulo_produto_chat(produto)}" for produto in prod_bonf)
                        with spinner_supernova("Salvando bonificação e blindando anexo..."):

                            path_anexo_bonf = ""
                            b64_anexo_str = ""
                            if anexo_bonf:
                                if not os.path.exists("uploads"):
                                    os.makedirs("uploads")
                                path_anexo_bonf = os.path.join("uploads", f"NF_{num_nota_bonf}_{anexo_bonf.name}")
                                anexo_bytes = anexo_bonf.getbuffer()
                                with open(path_anexo_bonf, "wb") as f_out: 
                                    f_out.write(anexo_bytes)
                                b64_anexo_str = base64.b64encode(anexo_bytes).decode("utf-8")

                            conn_b, db_tb = get_db_connection()
                            try:
                                cursor_b = conn_b.cursor()
                                cursor_b.execute(
                                    "INSERT INTO bonificacoes (numero_nota, loja, data_entrada, valor_bonificacao, status, produto_hortifruti, caminho_anexo, tipo_bonificacao, anexo_b64) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)" if db_tb == "postgres" else "INSERT INTO bonificacoes (numero_nota, loja, data_entrada, valor_bonificacao, status, produto_hortifruti, caminho_anexo, tipo_bonificacao, anexo_b64) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                    (num_nota_bonf.strip(), loja_bonf, dt_entrada_str, float(valor_bonf_val), status_bonf, produtos_bonf_texto, path_anexo_bonf, tipo_bonf_sel, b64_anexo_str)
                                )
                                conn_b.commit()
                                _carregar_bonificacoes_cached.clear()
                                _carregar_dados_baixa_operacional_cached.clear()
                                _limpar_cache_bi()
                                link_anexo_bonf_chat = None
                                erro_anexo_bonf_chat = None
                                if anexo_bonf:
                                    link_anexo_bonf_chat, erro_anexo_bonf_chat = enviar_anexo_google_drive(
                                        f"Bonificacao_{num_nota_bonf.strip()}_{anexo_bonf.name}",
                                        anexo_bytes,
                                        getattr(anexo_bonf, "type", None),
                                    )
                                mensagem_bonificacao_chat = (
                                    f"🎁 *{_rotulo_nova_bonificacao(tipo_bonf_sel)}*\n"
                                    f"Nota fiscal: {num_nota_bonf.strip()}\n"
                                    f"Tipo: {tipo_bonf_sel}\n"
                                    f"Loja: {loja_bonf}\n"
                                    f"Produtos:\n{produtos_bonf_chat}\n"
                                    f"Valor: R$ {fmt_ptbr(valor_bonf_val, 2)}\n"
                                    f"{emoji_status_nota(status_bonf)} Status: {status_bonf}\n"
                                    f"Data de entrada: {dt_entrada_str}\n"
                                    f"Cadastrado por: {user_info['nome']}"
                                )
                                if link_anexo_bonf_chat:
                                    mensagem_bonificacao_chat += f"\n\n📎 Anexo da bonificação no Drive: {link_anexo_bonf_chat}"
                                chat_bonificacao_enviado = enviar_notificacao_google_chat(mensagem_bonificacao_chat, thread_key=_thread_key_google_chat("bonificacao", num_nota_bonf.strip()))
                                status_chat_bonf = " Google Chat oficial notificado." if chat_bonificacao_enviado else " (Google Chat oficial não confirmou o envio; confira os Logs)."
                                if erro_anexo_bonf_chat:
                                    status_chat_bonf += " O PDF foi salvo no registro, mas não foi enviado ao Drive."
                                st.session_state["bonf_form_suf"] += 1
                                _flash_guardar("bonificacao", "success", "Bonificação salva com sucesso com anexo persistido!" + status_chat_bonf)
                                st.rerun()
                            except Exception as e:
                                conn_b.rollback()
                                st.error(f"Erro: {e}")
                            finally:
                                conn_b.close()

        st.markdown("---")
        st.subheader("📋 Registros de Bonificação e Consulta de Notas")
        lista_lojas_filtro_bonf = ["TODAS", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
        idx_filtro_bonf = 0
        if not is_admin and loja_atual_usuario in lista_lojas_filtro_bonf:
            idx_filtro_bonf = lista_lojas_filtro_bonf.index(loja_atual_usuario)

        with st.expander("🔍 Filtros de Busca", expanded=True):
            f_col1, f_col2, f_col3, f_col4 = st.columns(4)
            with f_col1: f_nota = st.text_input("Filtrar por N° Nota", value="", placeholder="", key="f_nota_bonf")
            with f_col2: f_loja = st.selectbox("Filtrar por Loja", options=lista_lojas_filtro_bonf, index=idx_filtro_bonf, placeholder="", key="f_loja_bonf")
            with f_col3: f_status = st.selectbox("Filtrar por Status", ["TODOS", "Disponível", "Parcialmente Utilizada", "Totalmente Utilizada"], placeholder="", key="f_status_bonf")
            with f_col4: f_prod = st.text_input("Filtrar por Produto", value="", placeholder="", key="f_prod_bonf")

        with spinner_supernova("Carregando registros de bonificação..."):
            df_bonf = _carregar_bonificacoes_cached().copy()

        if not df_bonf.empty:
            if f_nota.strip(): df_bonf = df_bonf[df_bonf["numero_nota"].str.contains(f_nota.strip(), case=False, na=False)]
            if f_loja != "TODAS": df_bonf = df_bonf[df_bonf["loja"] == f_loja]
            if f_status != "TODOS": df_bonf = df_bonf[df_bonf["status"] == f_status]
            if f_prod.strip(): df_bonf = df_bonf[df_bonf["produto_hortifruti"].str.contains(f_prod.strip(), case=False, na=False)]

            subtabs_tipo_bonf = st.tabs(["🎁 Bonificações", "🔀 Transferências de Bonificação"])
            with subtabs_tipo_bonf[0]:
                df_bonf_puro = df_bonf[df_bonf.get("tipo_bonificacao", "Bonificação").str.strip().str.lower() == "bonificação"].copy()
                st.markdown(f"**Registros de Bonificação Pura:** {len(df_bonf_puro)}")
                if not df_bonf_puro.empty:
                    df_bp_show = df_bonf_puro.copy()
                    df_bp_show["Valor (R$)"] = df_bp_show["valor_bonificacao"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                    df_bp_show["Anexo"] = df_bp_show.apply(lambda r: "📎 Disponível" if ((r.get("caminho_anexo") and os.path.exists(r["caminho_anexo"])) or bool(r.get("tem_anexo"))) else "Sem Anexo", axis=1)
                    df_bp_show = df_bp_show.rename(columns={"numero_nota": "N° Nota", "loja": "Loja", "data_entrada": "Data e Hora", "status": "Status", "produto_hortifruti": "Produto Hortifrúti"})
                    cols_ex_bp = df_bp_show[["N° Nota", "Loja", "Data e Hora", "Valor (R$)", "Status", "Produto Hortifrúti", "Anexo"]]
                    cols_ex_bp.index = range(1, len(cols_ex_bp) + 1)
                    st.dataframe(cols_ex_bp, use_container_width=True, height=280)
                else:
                    st.info("Nenhuma bonificação pura encontrada.")

            with subtabs_tipo_bonf[1]:
                df_bonf_transf = df_bonf[df_bonf.get("tipo_bonificacao", "").str.strip().str.lower() == "transferência de bonificação"].copy()
                st.markdown(f"**Registros de Transferência de Bonificação:** {len(df_bonf_transf)}")
                if not df_bonf_transf.empty:
                    df_bt_show = df_bonf_transf.copy()
                    df_bt_show["Valor (R$)"] = df_bt_show["valor_bonificacao"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                    df_bt_show["Anexo"] = df_bt_show.apply(lambda r: "📎 Disponível" if ((r.get("caminho_anexo") and os.path.exists(r["caminho_anexo"])) or bool(r.get("tem_anexo"))) else "Sem Anexo", axis=1)
                    df_bt_show = df_bt_show.rename(columns={"numero_nota": "N° Nota", "loja": "Loja", "data_entrada": "Data e Hora", "status": "Status", "produto_hortifruti": "Produto Hortifrúti"})
                    cols_ex_bt = df_bt_show[["N° Nota", "Loja", "Data e Hora", "Valor (R$)", "Status", "Produto Hortifrúti", "Anexo"]]
                    cols_ex_bt.index = range(1, len(cols_ex_bt) + 1)
                    st.dataframe(cols_ex_bt, use_container_width=True, height=280)
                else:
                    st.info("Nenhuma transferência de bonificação encontrada.")

            tot_bonf_val = float(df_bonf["valor_bonificacao"].sum())
            tot_disp_val = float(df_bonf[df_bonf["status"] == "Disponível"]["valor_bonificacao"].sum())
            tot_parc_val = float(df_bonf[df_bonf["status"] == "Parcialmente Utilizada"]["valor_bonificacao"].sum())
            tot_util_val = float(df_bonf[df_bonf["status"] == "Totalmente Utilizada"]["valor_bonificacao"].sum())

            kpi_b1, kpi_b2, kpi_b3, kpi_b4 = st.columns(4)
            kpi_b1.metric("Total Bonificado", f"R$ {fmt_ptbr(tot_bonf_val, 2)}")
            kpi_b2.metric("Disponível", f"R$ {fmt_ptbr(tot_disp_val, 2)}")
            kpi_b3.metric("Parcialmente Utilizada", f"R$ {fmt_ptbr(tot_parc_val, 2)}")
            kpi_b4.metric("Totalmente Utilizada", f"R$ {fmt_ptbr(tot_util_val, 2)}")

            st.markdown("---")
            pdf_bonf_bytes = gerar_pdf_bonificacoes(df_bonf)
            st.download_button(
                label="📥 Descarregar Relatório de Bonificação em PDF",
                data=pdf_bonf_bytes,
                file_name=f"Relatorio_Bonificacao_HortiControl_{datetime.now(ZoneInfo('America/Manaus')).strftime('%Y%m%d')}.pdf",
                mime="application/pdf", type="primary", key="btn_download_pdf_bonf"
            )
            st.markdown("")

            st.markdown("---")
            st.subheader("⚙️ Abertura de Anexo, Edição & Exclusão de Registro")
            opcoes_notas_editar = [(row["id"], f"Nota N° {row['numero_nota']} - {row['loja']} | Status: {row['status']} ({row['data_entrada']})") for _, row in df_bonf.iterrows()]
            col_ed1, col_ed2 = st.columns(2)
            with col_ed1:
                nota_selecionada_edicao = st.selectbox("Selecione o Registro para Gerenciar / Abrir Anexo", options=opcoes_notas_editar, format_func=lambda x: x[1], key="sel_registro_bonf_gerenciar")
            with col_ed2:
                st.write("")
                st.write("")
                if opcoes_notas_editar:
                    id_reg_atual = nota_selecionada_edicao[0]
                    reg_obj_atual = df_bonf[df_bonf["id"] == id_reg_atual].iloc[0]
                    caminho_nota_alvo = reg_obj_atual.get("caminho_anexo", "")
                    if caminho_nota_alvo or reg_obj_atual.get("tem_anexo"):
                        if st.button("🖼️ Abrir Anexo / Nota Fiscal", type="primary", key="btn_abrir_anexo_direto_tabela"):
                            with spinner_supernova("Carregando arquivo anexado..."):
                                conn_b64, _ = get_db_connection()
                                try:
                                    cur_b64 = conn_b64.cursor()
                                    cur_b64.execute("SELECT anexo_b64 FROM bonificacoes WHERE id = %s" if HAS_POSTGRES else "SELECT anexo_b64 FROM bonificacoes WHERE id = ?", (id_reg_atual,))
                                    res_b64 = cur_b64.fetchone()
                                finally:
                                    conn_b64.close()
                                exibir_foto_modal(caminho_nota_alvo, res_b64[0] if res_b64 else reg_obj_atual.get("anexo_b64"))
                    else:
                        st.warning("Este registo não possui ficheiro de nota anexado.")

            if opcoes_notas_editar:
                with st.form("form_edicao_direta_bonificacao", enter_to_submit=False):
                    st.markdown(f"**Editando Nota N° {reg_obj_atual['numero_nota']} ({reg_obj_atual['loja']})**")
                    data_atual_str = str(reg_obj_atual["data_entrada"]).split(" ")[0] if reg_obj_atual["data_entrada"] else ""
                    try: dt_obj_default = datetime.strptime(data_atual_str, "%d/%m/%Y").date()
                    except Exception: dt_obj_default = datetime.now(ZoneInfo("America/Manaus")).date()

                    col_e1, col_e2, col_e3, col_e4, col_e5, col_e6 = st.columns(6)
                    with col_e1: novo_val_nota_str = st.text_input("Valor (R$)", value=str(reg_obj_atual["valor_bonificacao"]).replace(".", ","))
                    with col_e2:
                        lista_lojas_alt = ["LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
                        idx_loja_alt = lista_lojas_alt.index(reg_obj_atual["loja"]) if reg_obj_atual["loja"] in lista_lojas_alt else 0
                        nova_loja_nota = st.selectbox("Loja", lista_lojas_alt, index=idx_loja_alt)
                    with col_e3:
                        tipos_bonf_edicao = ["Bonificação", "Transferência de Bonificação"]
                        tipo_atual_edicao = str(reg_obj_atual.get("tipo_bonificacao") or "Bonificação")
                        idx_tipo_atual_edicao = tipos_bonf_edicao.index(tipo_atual_edicao) if tipo_atual_edicao in tipos_bonf_edicao else 0
                        novo_tipo_bonf = st.selectbox("Tipo de Bonificação", tipos_bonf_edicao, index=idx_tipo_atual_edicao)
                    with col_e4:
                        nova_data_input = seletor_data_unificado("Data de Entrada (Livre)", "edit_bonf_dt", dentro_de_form=True)
                    with col_e5:
                        status_atuais_lst = ["Disponível", "Parcialmente Utilizada", "Totalmente Utilizada"]
                        idx_st_atual = status_atuais_lst.index(reg_obj_atual["status"]) if reg_obj_atual["status"] in status_atuais_lst else 0
                        novo_st_nota = st.selectbox("Status", status_atuais_lst, index=idx_st_atual)
                    with col_e6: novo_prod_nota = st.text_input("Produto Hortifrúti", value=reg_obj_atual["produto_hortifruti"])

                    novo_anexo_up = st.file_uploader("Substituir / Enviar Novo Anexo (Opcional)", type=["pdf", "png", "jpg", "jpeg"])
                    col_btn_up1, col_btn_up2 = st.columns(2)
                    with col_btn_up1: salvar_alt_bonf = st.form_submit_button("💾 Salvar Alterações", type="primary")
                    with col_btn_up2: excluir_bonf_btn = st.form_submit_button("🗑️ Excluir Bonificação", type="secondary")

                    if salvar_alt_bonf:
                        with spinner_supernova("Salvando alterações..."):
                            conn_up_dir, db_t_upd = get_db_connection()
                            try:
                                val_f_edit = parse_float_ptbr(novo_val_nota_str) if novo_val_nota_str else float(reg_obj_atual["valor_bonificacao"])
                                hora_antiga = "00:00:00"
                                if len(str(reg_obj_atual["data_entrada"]).split(" ")) > 1:
                                    hora_antiga = str(reg_obj_atual["data_entrada"]).split(" ")[1]
                                nova_data_str = f"{nova_data_input.strftime('%d/%m/%Y')} {hora_antiga}"

                                path_novo_arq = reg_obj_atual["caminho_anexo"]
                                b64_novo_arq = reg_obj_atual.get("anexo_b64", "")
                                bytes_up = None
                                if novo_anexo_up:
                                    if not os.path.exists("uploads"): os.makedirs("uploads")
                                    path_novo_arq = os.path.join("uploads", f"NF_EDIT_{reg_obj_atual['numero_nota']}_{novo_anexo_up.name}")
                                    bytes_up = novo_anexo_up.getbuffer()
                                    with open(path_novo_arq, "wb") as f_out: f_out.write(bytes_up)
                                    b64_novo_arq = base64.b64encode(bytes_up).decode("utf-8")

                                cursor_upd = conn_up_dir.cursor()
                                reg_id_b = int(id_reg_atual) if db_t_upd == "postgres" else id_reg_atual
                                if novo_anexo_up:
                                    cursor_upd.execute(
                                        "UPDATE bonificacoes SET valor_bonificacao = %s, loja = %s, data_entrada = %s, status = %s, produto_hortifruti = %s, tipo_bonificacao = %s, caminho_anexo = %s, anexo_b64 = %s WHERE id = %s" if db_t_upd == "postgres" else "UPDATE bonificacoes SET valor_bonificacao = ?, loja = ?, data_entrada = ?, status = ?, produto_hortifruti = ?, tipo_bonificacao = ?, caminho_anexo = ?, anexo_b64 = ? WHERE id = ?",
                                        (val_f_edit, nova_loja_nota, nova_data_str, novo_st_nota, novo_prod_nota, novo_tipo_bonf, path_novo_arq, b64_novo_arq, reg_id_b)
                                    )
                                else:
                                    cursor_upd.execute(
                                        "UPDATE bonificacoes SET valor_bonificacao = %s, loja = %s, data_entrada = %s, status = %s, produto_hortifruti = %s, tipo_bonificacao = %s WHERE id = %s" if db_t_upd == "postgres" else "UPDATE bonificacoes SET valor_bonificacao = ?, loja = ?, data_entrada = ?, status = ?, produto_hortifruti = ?, tipo_bonificacao = ? WHERE id = ?",
                                        (val_f_edit, nova_loja_nota, nova_data_str, novo_st_nota, novo_prod_nota, novo_tipo_bonf, reg_id_b)
                                    )
                                conn_up_dir.commit()
                                _carregar_bonificacoes_cached.clear()
                                _carregar_dados_baixa_operacional_cached.clear()
                                _limpar_cache_bi()
                                link_anexo_bonf_atualizado = None
                                erro_anexo_bonf_atualizado = None
                                if novo_anexo_up and bytes_up:
                                    link_anexo_bonf_atualizado, erro_anexo_bonf_atualizado = enviar_anexo_google_drive(
                                        f"Bonificacao_EDIT_{reg_obj_atual['numero_nota']}_{novo_anexo_up.name}",
                                        bytes_up,
                                        getattr(novo_anexo_up, "type", None),
                                    )
                                _campos_corrigidos_bonf = []
                                _valor_anterior_bonf = float(reg_obj_atual.get("valor_bonificacao") or 0.0)
                                if round(_valor_anterior_bonf, 2) != round(float(val_f_edit), 2):
                                    _campos_corrigidos_bonf.append(
                                        f"• Valor: R$ {fmt_ptbr(_valor_anterior_bonf, 2)} → R$ {fmt_ptbr(val_f_edit, 2)}"
                                    )
                                _loja_anterior_bonf = str(reg_obj_atual.get("loja") or "").strip()
                                if _loja_anterior_bonf != str(nova_loja_nota or "").strip():
                                    _campos_corrigidos_bonf.append(
                                        f"• Loja: {_loja_anterior_bonf or '—'} → {nova_loja_nota or '—'}"
                                    )
                                _produto_anterior_bonf = str(reg_obj_atual.get("produto_hortifruti") or "").strip()
                                if _produto_anterior_bonf != str(novo_prod_nota or "").strip():
                                    _campos_corrigidos_bonf.append(
                                        f"• Produto: {rotulo_produto_chat(_produto_anterior_bonf) or '—'} → {rotulo_produto_chat(novo_prod_nota) or '—'}"
                                    )
                                _data_anterior_bonf = str(reg_obj_atual.get("data_entrada") or "").split(" ")[0].strip()
                                _data_nova_bonf = nova_data_input.strftime("%d/%m/%Y") if nova_data_input else ""
                                if _data_anterior_bonf != _data_nova_bonf:
                                    _campos_corrigidos_bonf.append(
                                        f"• Data de entrada: {_data_anterior_bonf or '—'} → {_data_nova_bonf or '—'}"
                                    )
                                _status_anterior_bonf = str(reg_obj_atual.get("status") or "").strip()
                                if _status_anterior_bonf != str(novo_st_nota or "").strip():
                                    _campos_corrigidos_bonf.append(
                                        f"• Status: {_status_anterior_bonf or '—'} → {novo_st_nota or '—'}"
                                    )
                                _tipo_anterior_bonf = str(reg_obj_atual.get("tipo_bonificacao") or "Bonificação").strip()
                                if _tipo_anterior_bonf != str(novo_tipo_bonf or "").strip():
                                    _campos_corrigidos_bonf.append(
                                        f"• Tipo de bonificação: {_tipo_anterior_bonf} → {novo_tipo_bonf}"
                                    )
                                if novo_anexo_up:
                                    _campos_corrigidos_bonf.append(f"• Anexo: substituído por {novo_anexo_up.name}")

                                _lista_campos_corrigidos_bonf = (
                                    "\n".join(_campos_corrigidos_bonf)
                                    if _campos_corrigidos_bonf
                                    else "• Nenhum campo diferente foi detectado."
                                )
                                _o_b, _u_b, _s_b, _c_b = saldo_real_nf_no_banco(conn_up_dir, db_t_upd, reg_obj_atual["numero_nota"])
                                _msg_bonf_atualizada = (
                                    "📝 *CORREÇÃO DE BONIFICAÇÃO*\n"
                                    f"Nota fiscal: {reg_obj_atual['numero_nota']}\n"
                                    f"Campos corrigidos:\n{_lista_campos_corrigidos_bonf}\n"
                                    f"Saldo original da nota (soma de todas as linhas): R$ {fmt_ptbr(_o_b, 2)}\n"
                                    f"Total utilizado em baixas: R$ {fmt_ptbr(_u_b, 2)}\n"
                                    f"{bloco_saldo_chat('Saldo disponível após a correção', _o_b, _u_b, _c_b)}\n"
                                    f"Data da correção: {datetime.now(ZoneInfo('America/Manaus')).strftime('%d/%m/%Y %H:%M:%S')}\n"
                                    f"Corrigido por: {user_info['nome']}"
                                )
                                if link_anexo_bonf_atualizado:
                                    _msg_bonf_atualizada += f"\n\n📎 Novo anexo no Drive: {link_anexo_bonf_atualizado}"
                                _chat_bonf_atualizada_ok = enviar_notificacao_google_chat(
                                    _msg_bonf_atualizada,
                                    thread_key=_thread_key_google_chat("bonificacao", reg_obj_atual["numero_nota"]),
                                )
                                if _chat_bonf_atualizada_ok:
                                    st.success("Registro atualizado e correção enviada ao Google Chat (espaço de teste).")
                                else:
                                    st.warning("Registro atualizado, mas o espaço de teste não confirmou o envio. Confira os Logs.")
                                if erro_anexo_bonf_atualizado:
                                    st.warning("O anexo novo foi salvo no registro, mas não foi enviado ao Drive.")
                                st.rerun()
                            except Exception as e:
                                conn_up_dir.rollback()
                                st.error(f"Erro ao atualizar: {e}")
                            finally:
                                conn_up_dir.close()

                    if excluir_bonf_btn:
                        with spinner_supernova("Excluindo bonificação..."):
                            conn_del_b, db_td_b = get_db_connection()
                            try:
                                cursor_db = conn_del_b.cursor()
                                cursor_db.execute(
                                    "DELETE FROM bonificacoes WHERE id = %s" if db_td_b == "postgres" else "DELETE FROM bonificacoes WHERE id = ?",
                                    (int(id_reg_atual) if db_td_b == "postgres" else id_reg_atual,)
                                )
                                conn_del_b.commit()
                                _carregar_bonificacoes_cached.clear()
                                _carregar_dados_baixa_operacional_cached.clear()
                                _limpar_cache_bi()
                                st.success("Bonificação excluída com sucesso!")
                                st.rerun()
                            except Exception as e:
                                conn_del_b.rollback()
                                st.error(f"Erro ao excluir: {e}")
                            finally:
                                conn_del_b.close()
        else:
            st.info("Nenhuma bonificação encontrada.")

    elif menu == "Controle de Baixa de Avarias":
        with spinner_supernova("Carregando baixas de avarias..."):
            st.title("📉 Registro de Baixas das Avarias")
        loja_ativa_sessao = user_info.get("loja_atual", "LOJA 02 NOVA CIDADE")

        def _normalizar_chave_baixa(valor):
            texto = unicodedata.normalize("NFKD", str(valor or ""))
            texto = "".join(caractere for caractere in texto if not unicodedata.combining(caractere))
            texto = re.sub(r"[^a-z0-9]+", "", texto.casefold())
            # Unifica cadastros antigos como "Loja 2", "Loja 02" e o nome
            # completo da unidade, evitando que notas sumam por variação do nome.
            loja_match = re.search(r"loja0*(\d+)", texto)
            if loja_match:
                return f"loja{int(loja_match.group(1))}"
            return texto

        def _eh_nota_transferencia_baixa(tipo):
            return "transferencia" in _normalizar_chave_baixa(tipo)

        if "baixa_form_suffix" not in st.session_state:
            st.session_state["baixa_form_suffix"] = 0
        bx_suf = st.session_state["baixa_form_suffix"]
        _flash_mostrar("baixa")

        df_baixar_hist, df_todas_bonf = _carregar_dados_baixa_operacional_cached()

        total_baixado_por_nota = {}
        total_baixado_global_por_nf = {}
        notas_transf_ja_utilizadas = set()
        if not df_baixar_hist.empty:
            totais_por_nf = df_baixar_hist.groupby(["loja_baixa", "nf_b_entrada"])["valor_total_avaria"].sum()
            for (loja_nf, nf_e), val_bx in totais_por_nf.items():
                chave_nf_loja = (_normalizar_chave_baixa(loja_nf), str(nf_e).strip())
                total_baixado_por_nota[chave_nf_loja] = float(val_bx)
            for nf_e, valor_baixado in df_baixar_hist.groupby(df_baixar_hist["nf_b_entrada"].astype(str).str.strip())["valor_total_avaria"].sum().items():
                total_baixado_global_por_nf[nf_e] = _r2(valor_baixado)
            
            for _, r_bx in df_baixar_hist.iterrows():
                ref_transf_usada = str(r_bx["ref_bon_transferen"]).strip()
                if ref_transf_usada:
                    loja_baixa_usada = _normalizar_chave_baixa(r_bx.get("loja_baixa", ""))
                    notas_transf_ja_utilizadas.add((loja_baixa_usada, ref_transf_usada))

        # Valor original por NF = soma de TODAS as linhas cadastradas com aquele número (exceto transferências).
        orig_por_nf = {}
        if not df_todas_bonf.empty:
            for _, r_o in df_todas_bonf.iterrows():
                if _eh_nota_transferencia_baixa(str(r_o.get("tipo_bonificacao", "Bonificação"))):
                    continue
                k_o = str(r_o["numero_nota"]).strip()
                orig_por_nf[k_o] = _r2(orig_por_nf.get(k_o, 0.0) + float(r_o["valor_bonificacao"] or 0.0))

        atualizacoes_status_bonf = []
        if not df_todas_bonf.empty:
            for _, r_b in df_todas_bonf.iterrows():
                num_nf_b = str(r_b["numero_nota"]).strip()
                tipo_b_reg = str(r_b.get("tipo_bonificacao", "Bonificação")).strip().lower()
                val_orig_b = float(r_b["valor_bonificacao"])

                if _eh_nota_transferencia_baixa(tipo_b_reg):
                    if (_normalizar_chave_baixa(r_b.get("loja", "")), num_nf_b) in notas_transf_ja_utilizadas:
                        novo_st_auto = "Totalmente Utilizada"
                    else:
                        novo_st_auto = "Disponível"
                else:
                    baixado_b = total_baixado_global_por_nf.get(num_nf_b, 0.0)
                    saldo_b = _r2(max(0.0, orig_por_nf.get(num_nf_b, val_orig_b) - baixado_b))
                    if saldo_b <= 0:
                        novo_st_auto = "Totalmente Utilizada"
                    elif baixado_b > 0:
                        novo_st_auto = "Parcialmente Utilizada"
                    else:
                        novo_st_auto = "Disponível"

                if r_b["status"] != novo_st_auto:
                    atualizacoes_status_bonf.append((novo_st_auto, r_b["id"]))

        if atualizacoes_status_bonf:
            conn_b_all, db_tb_all = get_db_connection()
            try:
                cur_st_up = conn_b_all.cursor()
                for novo_status_bonf, id_bonf in atualizacoes_status_bonf:
                    r_b_id = int(id_bonf) if db_tb_all == "postgres" else id_bonf
                    cur_st_up.execute(
                        "UPDATE bonificacoes SET status = %s WHERE id = %s" if db_tb_all == "postgres" else "UPDATE bonificacoes SET status = ? WHERE id = ?",
                        (novo_status_bonf, r_b_id),
                    )
                conn_b_all.commit()
                _carregar_dados_baixa_operacional_cached.clear()
                _carregar_bonificacoes_cached.clear()
                _limpar_cache_bi()
            except Exception:
                conn_b_all.rollback()
            finally:
                conn_b_all.close()

        dict_valor_orig_por_nf = {}
        if not df_todas_bonf.empty:
            for _, r_b in df_todas_bonf.iterrows():
                chave_valor_nf = (_normalizar_chave_baixa(r_b.get("loja", "")), str(r_b["numero_nota"]).strip())
                dict_valor_orig_por_nf[chave_valor_nf] = float(r_b["valor_bonificacao"])

        notas_com_saldo_ativa = []
        notas_com_saldo_todas_lojas = []
        notas_transf_ativa = []
        saldo_geral_somado_ativa = 0.0

        nfs_ja_listadas = set()
        if not df_todas_bonf.empty:
            for _, r_bonf in df_todas_bonf.iterrows():
                num_nf_ent = str(r_bonf["numero_nota"]).strip()
                val_original = float(r_bonf["valor_bonificacao"])
                tipo_b_reg = str(r_bonf.get("tipo_bonificacao", "Bonificação"))
                loja_reg = str(r_bonf.get("loja", ""))
                
                item_dict = {
                    "id": r_bonf["id"],
                    "nf_entrada": num_nf_ent,
                    "loja": loja_reg,
                    "produto": r_bonf.get("produto_hortifruti", "N/A"),
                    "valor_original": val_original
                }
                
                if _eh_nota_transferencia_baixa(tipo_b_reg):
                    if (_normalizar_chave_baixa(loja_reg), num_nf_ent) not in notas_transf_ja_utilizadas:
                        item_dict["saldo_restante"] = val_original
                        notas_transf_ativa.append(item_dict)
                else:
                    # A mesma NF pode ter várias linhas: lista 1 vez, com o original somado e o total baixado da NF.
                    if num_nf_ent in nfs_ja_listadas:
                        continue
                    nfs_ja_listadas.add(num_nf_ent)
                    val_original = orig_por_nf.get(num_nf_ent, val_original)
                    item_dict["valor_original"] = val_original
                    ja_baixado = total_baixado_global_por_nf.get(num_nf_ent, 0.0)
                    saldo_restante_nota = _r2(max(0.0, val_original - ja_baixado))
                    
                    if saldo_restante_nota > 0:
                        item_dict["saldo_restante"] = saldo_restante_nota
                        notas_com_saldo_todas_lojas.append(item_dict.copy())
                        termo_loja = loja_ativa_sessao.split("-")[0].strip().upper()
                        if is_admin or termo_loja in loja_reg.upper():
                            saldo_geral_somado_ativa += saldo_restante_nota
                            notas_com_saldo_ativa.append(item_dict)

        st.markdown(f"""
        <div style="display: flex; align-items: center; gap: 10px; background: rgba(30, 35, 42, 0.9); padding: 12px 18px; border-radius: 8px; border: 1px solid rgba(255,255,255,0.15); margin-bottom: 15px;">
            <span style="font-size: 20px;">💳</span>
            <span style="color: #FFFFFF; font-weight: 700; font-size: 15px;">Saldo Total Disponível ({loja_ativa_sessao}): R$ {fmt_ptbr(saldo_geral_somado_ativa, 2)}</span>
        </div>
        """, unsafe_allow_html=True)

        def _rotulo_produto_baixa(item):
            if item is None:
                return ""
            c_prod, c_bar, nome_prod = item
            # O código de barras 2363 é exclusivo do MAMAO KG na planilha.
            # Mostrá-lo no início faz o seletor priorizar o item ao pesquisar 2363.
            if c_prod == "165660" and c_bar == "2363" and _normalizar_cabecalho_excel(nome_prod) == "mamao kg":
                return f"{c_bar} | Código: {c_prod} | {nome_prod}"
            return f"{c_prod} | Barras: {c_bar} | {nome_prod}"

        def _valor_produto_baixa(item):
            if item is None:
                return ""
            c_prod, c_bar, nome_prod = item
            return f"{c_prod} | Barras: {c_bar} | {nome_prod}"

        with st.expander("➕ Registrar Nova Baixa de Avaria", expanded=False):
            chave_busca_prod_baixa = f"bx_prod_busca_{bx_suf}"
            chave_resultados_prod_baixa = f"bx_prod_resultados_{bx_suf}"
            chave_selecionados_prod_baixa = f"bx_prod_selecionados_{bx_suf}"
            st.session_state.setdefault(chave_resultados_prod_baixa, [])
            st.session_state.setdefault(chave_selecionados_prod_baixa, [])
            with st.form(f"form_busca_prod_baixa_{bx_suf}", enter_to_submit=True):
                st.text_input(
                    "Pesquisar produto por código, barras ou nome",
                    key=chave_busca_prod_baixa,
                    placeholder="Digite o código ou parte do nome",
                )
                st.form_submit_button(
                    "🔎 Pesquisar produto",
                    on_click=_buscar_produto_selecao_callback,
                    args=(
                        chave_busca_prod_baixa,
                        chave_resultados_prod_baixa,
                        chave_selecionados_prod_baixa,
                        "baixa",
                    ),
                )

            resultados_prod_baixa = st.session_state[chave_resultados_prod_baixa]
            produto_baixa_ja_selecionado = (
                len(resultados_prod_baixa) == 1
                and st.session_state.get(chave_busca_prod_baixa) == (
                    f"{resultados_prod_baixa[0][0] or 'S/Cód'} | "
                    f"Barras: {resultados_prod_baixa[0][1] or 'S/Barras'} | "
                    f"{resultados_prod_baixa[0][2]}"
                )
            )
            if resultados_prod_baixa and not produto_baixa_ja_selecionado:
                st.caption("Mais de um produto encontrado. Escolha um para preencher a pesquisa:")
                for indice_resultado_baixa, produto_resultado_baixa in enumerate(resultados_prod_baixa):
                    rotulo_resultado_baixa = (
                        f"{produto_resultado_baixa[0] or 'S/Cód'} | "
                        f"Barras: {produto_resultado_baixa[1] or 'S/Barras'} | "
                        f"{produto_resultado_baixa[2]}"
                    )
                    st.button(
                        rotulo_resultado_baixa,
                        key=f"btn_add_prod_baixa_{bx_suf}_{indice_resultado_baixa}",
                        on_click=_selecionar_produto_busca,
                        args=(
                            produto_resultado_baixa,
                            chave_busca_prod_baixa,
                            chave_resultados_prod_baixa,
                            chave_selecionados_prod_baixa,
                            "baixa",
                        ),
                    )
            elif not resultados_prod_baixa and st.session_state.get(chave_busca_prod_baixa, "").strip():
                st.info("Nenhum produto encontrado. A busca numérica procura código interno ou código de barras exatos.")

            produtos_selecionados_baixa = st.session_state[chave_selecionados_prod_baixa]
            if produtos_selecionados_baixa:
                st.caption(f"Produtos selecionados para esta baixa: {len(produtos_selecionados_baixa)}")
                for indice_prod_baixa, produto_selecionado in enumerate(produtos_selecionados_baixa):
                    col_prod_baixa, col_remover_prod_baixa = st.columns([5, 1])
                    col_prod_baixa.write(_rotulo_produto_baixa(produto_selecionado))
                    if col_remover_prod_baixa.button(
                        "Remover",
                        key=f"btn_remover_prod_baixa_{bx_suf}_{indice_prod_baixa}",
                    ):
                        st.session_state[chave_selecionados_prod_baixa] = [
                            item for indice, item in enumerate(produtos_selecionados_baixa)
                            if indice != indice_prod_baixa
                        ]
                        st.rerun()
            lista_lojas_reg = ["LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
            idx_l_ativa = lista_lojas_reg.index(loja_ativa_sessao) if loja_ativa_sessao in lista_lojas_reg else 0
            lojas_baixa_sel = st.selectbox("LOJAS", options=lista_lojas_reg, index=idx_l_ativa, key=f"bx_loja_{bx_suf}")

            loja_baixa_norm = _normalizar_chave_baixa(lojas_baixa_sel)
            opcoes_transf_ref = list(dict.fromkeys(
                str(item["nf_entrada"]).strip()
                for item in notas_transf_ativa
                if _normalizar_chave_baixa(item.get("loja", "")) == loja_baixa_norm
                and str(item.get("nf_entrada", "")).strip()
            ))
            opcoes_nf_entrada = list(dict.fromkeys(
                str(item["nf_entrada"]).strip()
                for item in notas_com_saldo_todas_lojas
                if (
                    _normalizar_chave_baixa(item.get("loja", "")) == "loja2"
                    or _normalizar_chave_baixa(item.get("loja", "")) == loja_baixa_norm
                )
                and str(item.get("nf_entrada", "")).strip()
            ))
            ref_key_bx = f"bx_ref_transf_sel_{bx_suf}"
            nf_key_bx = f"bx_nf_ent_{bx_suf}"
            if st.session_state.get(ref_key_bx, "") not in [""] + opcoes_transf_ref:
                st.session_state[ref_key_bx] = ""
            if st.session_state.get(nf_key_bx, "") not in [""] + opcoes_nf_entrada:
                st.session_state[nf_key_bx] = ""

            if st.session_state.pop(f"bx_limpar_produtos_apos_salvar_{bx_suf}", False):
                st.session_state.pop(f"bx_produtos_prev_{bx_suf}", None)
                for chave_campo in list(st.session_state.keys()):
                    if str(chave_campo).startswith((
                        f"bx_prod_{bx_suf}_",
                        f"bx_qtd_{bx_suf}_",
                        f"bx_val_{bx_suf}_",
                    )):
                        st.session_state.pop(chave_campo, None)
                st.session_state.pop(f"bx_file_{bx_suf}", None)

            produtos_baixa_textos = [_valor_produto_baixa(item) for item in produtos_selecionados_baixa]
            produtos_prev_key = f"bx_produtos_prev_{bx_suf}"
            produtos_previos = st.session_state.get(produtos_prev_key, [])
            for produto_removido in set(produtos_previos) - set(produtos_baixa_textos):
                hash_removido = hashlib.sha1(produto_removido.encode("utf-8")).hexdigest()[:12]
                st.session_state.pop(f"bx_qtd_{bx_suf}_{hash_removido}", None)
                st.session_state.pop(f"bx_val_{bx_suf}_{hash_removido}", None)
            st.session_state[produtos_prev_key] = produtos_baixa_textos
            with st.form(f"form_registro_baixa_modelo_{bx_suf}", clear_on_submit=False, enter_to_submit=False):
                ref_bon_transf = st.selectbox(
                    "Ref. Bon. transferência (opcional)",
                    options=[""] + opcoes_transf_ref,
                    key=ref_key_bx,
                    placeholder=" ",
                )
                nf_b_entrada_sel = st.selectbox(
                    "NF de B. ENTRADA",
                    options=[""] + opcoes_nf_entrada,
                    key=nf_key_bx,
                    placeholder=" ",
                )

                produtos_baixa = []
                for indice_produto, produto_selecionado in enumerate(produtos_selecionados_baixa):
                    produto = _valor_produto_baixa(produto_selecionado)
                    chave_produto_hash = hashlib.sha1(produto.encode("utf-8")).hexdigest()[:12]
                    st.markdown(f"**Produto {indice_produto + 1}: {_rotulo_produto_baixa(produto_selecionado)}**")
                    col_qtd, col_valor = st.columns(2)
                    with col_qtd:
                        quantidade = st.text_input(
                            "Qtd (kg/cx)",
                            value="",
                            placeholder="",
                            key=f"bx_qtd_{bx_suf}_{chave_produto_hash}",
                        )
                    with col_valor:
                        valor = st.text_input(
                            "Valor Total Avaria (R$)",
                            value="",
                            placeholder="",
                            key=f"bx_val_{bx_suf}_{chave_produto_hash}",
                        )
                    produtos_baixa.append((produto, quantidade, valor))

                nf_baixa_file = st.file_uploader("NF da baixa (Anexo)", type=["pdf", "png", "jpg", "jpeg"], key=f"bx_file_{bx_suf}")

                col_dm1, col_dm2 = st.columns(2)
                with col_dm1:
                    data_baixa_man = seletor_data_unificado("Data da Baixa (Livre)", f"bx_dt_{bx_suf}", dentro_de_form=True)
                with col_dm2:
                    hora_baixa_aut = datetime.now(ZoneInfo("America/Manaus")).strftime('%H:%M:%S')
                    st.text_input("Hora da Baixa", value=hora_baixa_aut, disabled=True, key=f"bx_hr_{bx_suf}")

                data_hora_baixa_str = f"{data_baixa_man.strftime('%d/%m/%Y')} {hora_baixa_aut}" if data_baixa_man else ""
                btn_enviar_baixa = st.form_submit_button("✅ Registrar Baixa", type="primary")

                if btn_enviar_baixa:
                    is_loja_02 = str(lojas_baixa_sel).strip().upper() == "LOJA 02 NOVA CIDADE"
                    ref_transf_limpa = str(ref_bon_transf or "").strip()
                    nf_b_entrada_sel = str(nf_b_entrada_sel or "").strip()
                    linhas_baixa_validas = []
                    erros_produtos = []
                    for indice_produto, (produto, quantidade_str, valor_str) in enumerate(produtos_baixa, start=1):
                        produto = str(produto or "").strip()
                        quantidade_str = str(quantidade_str or "").strip()
                        valor_str = str(valor_str or "").strip()
                        if not produto and not quantidade_str and not valor_str:
                            continue
                        if not produto:
                            erros_produtos.append(f"Selecione o Produto Hortifrúti da linha {indice_produto}.")
                            continue
                        try:
                            quantidade_f = parse_float_ptbr(quantidade_str)
                            valor_f = parse_float_ptbr(valor_str)
                        except Exception:
                            erros_produtos.append(f"Confira a quantidade e o valor do produto da linha {indice_produto}.")
                            continue
                        if quantidade_f <= 0:
                            erros_produtos.append(f"A quantidade do produto da linha {indice_produto} deve ser maior que zero.")
                        if valor_f <= 0:
                            erros_produtos.append(f"O valor da avaria do produto da linha {indice_produto} deve ser maior que zero.")
                        linhas_baixa_validas.append({
                            "produto": produto,
                            "quantidade": float(quantidade_f),
                            "valor": float(valor_f),
                        })

                    if not lojas_baixa_sel:
                        st.error("Preencha a Loja.")
                    elif erros_produtos:
                        for erro_produto in erros_produtos:
                            st.error(erro_produto)
                    elif not linhas_baixa_validas:
                        st.error("Informe pelo menos um produto para registrar a baixa.")
                    else:
                        ref_transf_gravar = ref_transf_limpa if ref_transf_limpa else ("N/A (LOJA 02)" if is_loja_02 else "N/A (SEM TRANSFERÊNCIA DISPONÍVEL)")
                        valor_total_baixa = sum(item["valor"] for item in linhas_baixa_validas)
                        with spinner_supernova("Registrando baixa de avaria e blindando anexo..."):
                            todas_as_notas_com_saldo = notas_com_saldo_todas_lojas + notas_transf_ativa
                            nota_selecionada_dict = next(
                                (item for item in todas_as_notas_com_saldo
                                 if str(item["nf_entrada"]).strip() == nf_b_entrada_sel
                                 and (
                                     _normalizar_chave_baixa(item.get("loja", "")) == "loja2"
                                     or _normalizar_chave_baixa(item.get("loja", "")) == loja_baixa_norm
                                 )),
                                None,
                            )
                            if not nf_b_entrada_sel:
                                nota_selecionada_dict = {"saldo_restante": 0.0, "sem_vinculo": True}
                            if nf_b_entrada_sel and not nota_selecionada_dict:
                                st.error("Nota de entrada indisponível para a loja selecionada.")
                            elif nota_selecionada_dict and not nota_selecionada_dict.get("sem_vinculo") and round(valor_total_baixa, 2) > round(float(nota_selecionada_dict["saldo_restante"]), 2):
                                st.error("❌ O valor total dos produtos ultrapassa o saldo restante da nota!")
                            else:
                                path_nf_baixa = ""
                                b64_nf_baixa = ""
                                if nf_baixa_file:
                                    _prefixo_arq = ref_transf_limpa if ref_transf_limpa else ("LOJA02" if is_loja_02 else "SEM_REF")
                                    caminho_absoluto_baixa, path_nf_baixa = _caminho_upload_seguro(
                                        f"NF_BAIXA_{_prefixo_arq}",
                                        nf_baixa_file.name,
                                    )
                                    bytes_baixa = nf_baixa_file.getbuffer()
                                    with open(caminho_absoluto_baixa, "wb") as f_out:
                                        f_out.write(bytes_baixa)
                                    b64_nf_baixa = base64.b64encode(bytes_baixa).decode("utf-8")

                                saldo_disponivel_da_nota_referenciada = float(nota_selecionada_dict["saldo_restante"]) if not nota_selecionada_dict.get("sem_vinculo") else 0.0
                                novo_saldo_restante_nota = _r2(max(0.0, saldo_disponivel_da_nota_referenciada - valor_total_baixa)) if not nota_selecionada_dict.get("sem_vinculo") else 0.0
                                conn_ins, db_tins = get_db_connection()
                                try:
                                    cursor_ins = conn_ins.cursor()
                                    sql_insert_baixa = """
                                        INSERT INTO baixas_avarias (
                                            loja_baixa, data_baixa, ref_bon_transferen, nf_baixa,
                                            nf_b_entrada, produto_hortifruti, quantidade_kg_cx,
                                            valor_total_avaria, saldo_restante_nota, saldo_total_disponivel,
                                            nf_baixa_b64
                                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                                    """ if db_tins == "postgres" else """
                                        INSERT INTO baixas_avarias (
                                            loja_baixa, data_baixa, ref_bon_transferen, nf_baixa,
                                            nf_b_entrada, produto_hortifruti, quantidade_kg_cx,
                                            valor_total_avaria, saldo_restante_nota, saldo_total_disponivel,
                                            nf_baixa_b64
                                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                    """
                                    for item_baixa in linhas_baixa_validas:
                                        cursor_ins.execute(
                                            sql_insert_baixa,
                                            (
                                                lojas_baixa_sel, data_hora_baixa_str, ref_transf_gravar,
                                                path_nf_baixa, nf_b_entrada_sel, item_baixa["produto"],
                                                item_baixa["quantidade"], item_baixa["valor"],
                                                float(novo_saldo_restante_nota),
                                                float(saldo_disponivel_da_nota_referenciada), b64_nf_baixa,
                                            ),
                                        )

                                    if nota_selecionada_dict.get("sem_vinculo"):
                                        st_auto_l2 = "Sem NF de entrada vinculada"
                                    elif novo_saldo_restante_nota <= 0:
                                        st_auto_l2 = "Totalmente Utilizada"
                                    else:
                                        st_auto_l2 = "Parcialmente Utilizada"

                                    if nf_b_entrada_sel and nota_selecionada_dict.get("id") is not None:
                                        cursor_ins.execute(
                                            "UPDATE bonificacoes SET status = %s WHERE id = %s" if db_tins == "postgres" else "UPDATE bonificacoes SET status = ? WHERE id = ?",
                                            (st_auto_l2, nota_selecionada_dict["id"])
                                        )

                                    _transferencia_bonificacao_atualizada = False
                                    if ref_transf_limpa:
                                        cursor_ins.execute(
                                            "UPDATE bonificacoes SET status = 'Totalmente Utilizada' WHERE TRIM(numero_nota) = TRIM(%s) AND LOWER(tipo_bonificacao) LIKE '%%transferência%%' AND UPPER(TRIM(loja)) = UPPER(TRIM(%s))" if db_tins == "postgres" else "UPDATE bonificacoes SET status = 'Totalmente Utilizada' WHERE TRIM(numero_nota) = TRIM(?) AND LOWER(tipo_bonificacao) LIKE '%transferência%' AND UPPER(TRIM(loja)) = UPPER(TRIM(?))",
                                            (ref_transf_limpa, lojas_baixa_sel)
                                        )
                                        _transferencia_bonificacao_atualizada = cursor_ins.rowcount > 0

                                    conn_ins.commit()
                                    _carregar_baixas_avarias_cached.clear()
                                    _carregar_dados_baixa_operacional_cached.clear()
                                    _carregar_bonificacoes_cached.clear()
                                    _limpar_cache_bi()

                                    if not ref_transf_limpa and is_loja_02:
                                        _linha_transf_chat = "Nota de transferência de bonificação: Não se aplica (entrada direta na Loja 02)\n"
                                    elif not ref_transf_limpa:
                                        _linha_transf_chat = "Nota de transferência de bonificação: Nenhuma disponível ou selecionada\n"
                                    else:
                                        _linha_transf_chat = (
                                            f"Nota de transferência de bonificação utilizada: {ref_transf_gravar}\n"
                                        )

                                    _linhas_produtos_chat = "\n".join(
                                        f"- {rotulo_produto_chat(item['produto'])}: {fmt_ptbr(item['quantidade'], 3)} kg/cx — R$ {fmt_ptbr(item['valor'], 2)}"
                                        for item in linhas_baixa_validas
                                    )
                                    if nf_b_entrada_sel and not nota_selecionada_dict.get("sem_vinculo"):
                                        # saldo REAL, lido do banco depois de gravar a baixa
                                        _o_nb, _u_nb, _s_nb, _c_nb = saldo_real_nf_no_banco(conn_ins, db_tins, nf_b_entrada_sel)
                                        _bloco_saldo_nova_baixa = bloco_saldo_chat("Saldo disponível após o uso", _o_nb, _u_nb, _c_nb)
                                    else:
                                        _bloco_saldo_nova_baixa = f"⚪ Saldo disponível após o uso: R$ {fmt_ptbr(novo_saldo_restante_nota, 2)}\n⚪ Status da nota de entrada: {st_auto_l2}"
                                    mensagem_baixa_chat = (
                                        "📉 *NOVA BAIXA DE AVARIA REGISTRADA*\n"
                                        f"Loja: {lojas_baixa_sel}\n"
                                        f"Data: {data_hora_baixa_str}\n"
                                        f"{_linha_transf_chat}"
                                        f"Nota de entrada de bonificação utilizada: {nf_b_entrada_sel or 'Nenhuma'}\n"
                                        f"Produtos:\n{_linhas_produtos_chat}\n"
                                        f"Valor total utilizado do saldo: R$ {fmt_ptbr(valor_total_baixa, 2)}\n"
                                        f"{_bloco_saldo_nova_baixa}\n"
                                        f"Registrado por: {user_info['nome']}"
                                    )
                                    link_anexo_baixa_chat = None
                                    erro_anexo_baixa_chat = None
                                    if nf_baixa_file:
                                        link_anexo_baixa_chat, erro_anexo_baixa_chat = enviar_anexo_google_drive(
                                            f"Baixa_Avaria_{lojas_baixa_sel}_{data_hora_baixa_str}_{nf_baixa_file.name}",
                                            bytes_baixa,
                                            getattr(nf_baixa_file, "type", None),
                                        )
                                        if link_anexo_baixa_chat:
                                            mensagem_baixa_chat += f"\n\n📎 Anexo da baixa no Drive: {link_anexo_baixa_chat}"
                                    _baixa_chat_ok = enviar_notificacao_google_chat(
                                        mensagem_baixa_chat,
                                        thread_key=_thread_key_google_chat("bonificacao", str(nf_b_entrada_sel).strip() or "sem-nota-entrada")
                                    )
                                    _status_baixa_chat = " Notificação enviada ao Google Chat oficial." if _baixa_chat_ok else " (O Google Chat oficial não confirmou o envio da notificação da baixa.)"
                                    if erro_anexo_baixa_chat:
                                        _status_baixa_chat += " O anexo foi salvo no registro, mas não foi enviado ao Drive."

                                    _flash_guardar("baixa", "success", "Baixa registrada com sucesso!" + _status_baixa_chat)
                                    # Formulário novo e limpo: troca o sufixo (produtos, NF, anexo, data, loja, quantidades e valores)
                                    _limpar_chaves_formulario(["bx_loja_", "bx_ref_transf_sel_", "bx_nf_ent_", "bx_produtos_sel_", "bx_produtos_prev_", "bx_prod_", "bx_qtd_", "bx_val_", "bx_file_", "bx_dt_", "bx_hr_"], bx_suf)
                                    st.session_state["baixa_form_suffix"] = bx_suf + 1
                                    st.rerun()
                                except Exception as e:
                                    conn_ins.rollback()
                                    st.error(f"Erro: {e}")
                                finally:
                                    conn_ins.close()

        if notas_com_saldo_ativa:
            with st.expander(f"📌 Notas de Bonificação com Saldo Disponível ({loja_ativa_sessao})", expanded=False):
                df_ns_show = pd.DataFrame(notas_com_saldo_ativa)
                df_ns_show["Valor Original (R$)"] = df_ns_show["valor_original"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                df_ns_show["Saldo Disponível (R$)"] = df_ns_show["saldo_restante"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                df_ns_show = df_ns_show.rename(columns={"nf_entrada": "N° Nota de Entrada", "produto": "Produto Hortifrúti"})
                st.dataframe(df_ns_show[["N° Nota de Entrada", "Produto Hortifrúti", "Valor Original (R$)", "Saldo Disponível (R$)"]], use_container_width=True, hide_index=True, height=180)

        if notas_transf_ativa:
            with st.expander("🔀 Planilha Separada: Notas de Transferência de Bonificação para Outras Lojas (Uso Único / Rastreio)", expanded=False):
                df_tr_show = pd.DataFrame(notas_transf_ativa)
                df_tr_show["Valor Original (R$)"] = df_tr_show["valor_original"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                df_tr_show["Saldo Disponível (R$)"] = df_tr_show["valor_original"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                df_tr_show = df_tr_show.rename(columns={"nf_entrada": "N° Nota de Transferência", "loja": "Loja Origem", "produto": "Produto Hortifrúti"})
                st.dataframe(df_tr_show[["N° Nota de Transferência", "Loja Origem", "Produto Hortifrúti", "Valor Original (R$)", "Saldo Disponível (R$)"]], use_container_width=True, hide_index=True, height=180)

        with st.expander("🔎 Conferir saldo de uma NF de B. ENTRADA (detalhe linha a linha)", expanded=False):
            nf_conf = st.text_input("Número da NF de B. ENTRADA", value="", key="conf_nf_bx").strip()
            if nf_conf:
                df_conf_o = df_todas_bonf[df_todas_bonf["numero_nota"].astype(str).str.strip() == nf_conf]
                df_conf_b = _carregar_baixas_avarias_cached()
                df_conf_b = df_conf_b[df_conf_b["nf_b_entrada"].astype(str).str.strip() == nf_conf]
                tot_o = _r2(df_conf_o["valor_bonificacao"].sum()) if not df_conf_o.empty else 0.0
                tot_b = _r2(df_conf_b["valor_total_avaria"].sum()) if not df_conf_b.empty else 0.0
                st.markdown(f"**Cadastro da NF ({len(df_conf_o)} linha(s)) — soma original: R$ {fmt_ptbr(tot_o, 2)}**")
                if not df_conf_o.empty:
                    df_conf_o_show = df_conf_o[["id", "loja", "tipo_bonificacao", "produto_hortifruti", "valor_bonificacao", "status"]].copy()
                    df_conf_o_show["valor_bonificacao"] = df_conf_o_show["valor_bonificacao"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                    df_conf_o_show = df_conf_o_show.rename(columns={"valor_bonificacao": "Valor Bonificação (R$)"})
                    st.dataframe(df_conf_o_show, use_container_width=True, hide_index=True)
                st.markdown(f"**Baixas da NF ({len(df_conf_b)} registro(s)) — soma utilizada: R$ {fmt_ptbr(tot_b, 2)}**")
                if not df_conf_b.empty:
                    df_conf_b_show = df_conf_b[["id", "loja_baixa", "data_baixa", "produto_hortifruti", "quantidade_kg_cx", "valor_total_avaria"]].copy()
                    df_conf_b_show["quantidade_kg_cx"] = df_conf_b_show["quantidade_kg_cx"].apply(lambda x: fmt_ptbr(x, 3))
                    df_conf_b_show["valor_total_avaria"] = df_conf_b_show["valor_total_avaria"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                    df_conf_b_show = df_conf_b_show.rename(columns={"valor_total_avaria": "Valor Total Avaria (R$)", "quantidade_kg_cx": "Qtd (kg/cx)"})
                    st.dataframe(df_conf_b_show, use_container_width=True, hide_index=True)
                st.markdown(f"**Saldo = R$ {fmt_ptbr(tot_o, 2)} − R$ {fmt_ptbr(tot_b, 2)} = R$ {fmt_ptbr(_r2(max(0.0, tot_o - tot_b)), 2)}**")

        st.markdown("---")
        lista_lojas_filtro_bx = ["TODAS", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
        idx_filtro_bx = 0
        if not is_admin and loja_atual_usuario in lista_lojas_filtro_bx:
            idx_filtro_bx = lista_lojas_filtro_bx.index(loja_atual_usuario)

        cont_planilha_bx = st.expander("📊 Planilha de Registro de Baixas das Avarias", expanded=False)
        with cont_planilha_bx:
            st.markdown("**🔍 Filtros da planilha de baixas**")
            fb1, fb2, fb3, fb4 = st.columns(4)
            with fb1: f_loja_bx = st.selectbox("Filtrar por Loja", options=lista_lojas_filtro_bx, index=idx_filtro_bx, placeholder="")
            with fb2: f_ref_bx = st.text_input("Filtrar por Ref. Bon.", value="", placeholder="")
            with fb3: f_nf_ent_bx = st.text_input("Filtrar por NF de B. ENTRADA", value="", placeholder="")
            with fb4: f_prod_bx = st.text_input("Filtrar por Produto", value="", placeholder="")

        with spinner_supernova("Carregando tabela de baixas..."):
            df_bx_table = _carregar_baixas_avarias_cached().copy()

        if not df_bx_table.empty:
            if f_loja_bx != "TODAS": df_bx_table = df_bx_table[df_bx_table["loja_baixa"] == f_loja_bx]
            if f_ref_bx.strip(): df_bx_table = df_bx_table[df_bx_table["ref_bon_transferen"].str.contains(f_ref_bx.strip(), case=False, na=False)]
            if f_nf_ent_bx.strip(): df_bx_table = df_bx_table[df_bx_table["nf_b_entrada"].astype(str).str.contains(f_nf_ent_bx.strip(), case=False, na=False)]
            if f_prod_bx.strip(): df_bx_table = df_bx_table[df_bx_table["produto_hortifruti"].str.contains(f_prod_bx.strip(), case=False, na=False)]

            if not df_bx_table.empty:
                df_display_plan = df_bx_table.copy()
                # Total utilizado = soma de TODAS as baixas (histórico completo, sem os filtros
                # da tela) feitas com o número da NF de B. ENTRADA.
                # Saldo Original = valor original cadastrado daquela NF de B. ENTRADA.
                # Saldo = Saldo Original - Total utilizado.
                # A mesma NF de B. ENTRADA pode ter VÁRIAS linhas no cadastro (uma por produto/loja/data)
                # e VÁRIAS baixas. Por isso: original = soma de todas as linhas cadastradas da NF;
                # utilizado = soma de todas as baixas da NF (comparando o número já sem espaços).
                dict_orig_nf_num = orig_por_nf
                dict_utilizado_nf_num = total_baixado_global_por_nf

                original_list, utilizado_calculado_list, saldo_calculado_list = [], [], []
                for _, row_bx in df_display_plan.iterrows():
                    nf_ent_item = str(row_bx["nf_b_entrada"]).strip()
                    v_utilizado = float(dict_utilizado_nf_num.get(nf_ent_item, 0.0))
                    v_original = dict_orig_nf_num.get(nf_ent_item)
                    original_list.append(v_original)
                    utilizado_calculado_list.append(v_utilizado)
                    saldo_calculado_list.append(_r2(max(0.0, v_original - v_utilizado)) if v_original is not None else None)

                df_display_plan["saldo_original_nf"] = original_list
                df_display_plan["saldo_restante_calculado"] = saldo_calculado_list
                df_display_plan["saldo_total_utilizado"] = utilizado_calculado_list

                pdf_bytes_bx = gerar_pdf_baixas(df_display_plan)
                with cont_planilha_bx:
                    st.download_button(
                        label="📥 Descarregar Planilha de Baixas de Avarias em PDF",
                        data=pdf_bytes_bx,
                        file_name=f"Registro_Baixas_Avarias_HortiControl_{datetime.now(ZoneInfo('America/Manaus')).strftime('%Y%m%d')}.pdf",
                        mime="application/pdf", type="primary", key="btn_download_pdf_planilha_baixas"
                    )
                    st.markdown("")

                    df_tabela_exibicao = df_display_plan.copy()
                    df_tabela_exibicao["Anexo"] = df_tabela_exibicao.apply(lambda r: "📎 Disponível" if ((r.get("nf_baixa") and os.path.exists(str(r["nf_baixa"]))) or bool(r.get("tem_anexo"))) else "Sem Anexo", axis=1)
                    df_tabela_exibicao["Saldo Original da NF"] = df_tabela_exibicao["saldo_original_nf"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}" if pd.notna(x) else "—")
                    df_tabela_exibicao["Saldo"] = df_tabela_exibicao["saldo_restante_calculado"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}" if pd.notna(x) else "—")
                    df_tabela_exibicao["Saldo Total Utilizado"] = df_tabela_exibicao["saldo_total_utilizado"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                    df_tabela_exibicao["Valor Total Avaria (R$)"] = df_tabela_exibicao["valor_total_avaria"].apply(lambda x: f"R$ {fmt_ptbr(x, 2)}")
                    df_tabela_exibicao["Qtd (kg/cx)"] = df_tabela_exibicao["quantidade_kg_cx"].apply(lambda x: fmt_ptbr(x, 3))
                
                    df_tabela_final = df_tabela_exibicao.rename(columns={
                        "loja_baixa": "LOJAS", "data_baixa": "Data Baixa", "ref_bon_transferen": "Ref. Bon.",
                        "nf_b_entrada": "NF de B. ENTRADA", "produto_hortifruti": "Produto Hortifrúti",
                    })

                    cols_para_mostrar = ["LOJAS", "Data Baixa", "Ref. Bon.", "Anexo", "NF de B. ENTRADA", "Produto Hortifrúti", "Qtd (kg/cx)", "Valor Total Avaria (R$)", "Saldo Original da NF", "Saldo Total Utilizado", "Saldo"]

                    st.markdown("**Clique em qualquer linha da planilha abaixo para abrir instantaneamente o anexo correspondente:**")
                    evento_selecao = st.dataframe(
                        df_tabela_final[cols_para_mostrar], 
                        use_container_width=True, hide_index=True, height=320,
                        on_select="rerun", selection_mode="single-row"
                    )

                    linhas_selecionadas = evento_selecao.get("selection", {}).get("rows", [])
                    if linhas_selecionadas:
                        idx_selecionado = linhas_selecionadas[0]
                        reg_clicado = df_display_plan.iloc[idx_selecionado]
                        caminho_anexo_clicado = reg_clicado.get("nf_baixa", "")
                    
                        if caminho_anexo_clicado or reg_clicado.get("tem_anexo"):
                            with spinner_supernova("Carregando anexo..."):
                                conn_b64_l, _ = get_db_connection()
                                try:
                                    cur_b64_l = conn_b64_l.cursor()
                                    cur_b64_l.execute("SELECT nf_baixa_b64 FROM baixas_avarias WHERE id = %s" if HAS_POSTGRES else "SELECT nf_baixa_b64 FROM baixas_avarias WHERE id = ?", (int(reg_clicado['id']),))
                                    res_b64_l = cur_b64_l.fetchone()
                                finally:
                                    conn_b64_l.close()
                                exibir_foto_modal(caminho_anexo_clicado, res_b64_l[0] if res_b64_l else reg_clicado.get("nf_baixa_b64"))

                st.markdown("---")
                st.subheader("⚙️ Gerenciamento: Editar ou Excluir Registro de Baixa")
                opcoes_baixas_editar = [(row["id"], f"Loja: {row['loja_baixa']} | Ref: {row['ref_bon_transferen']} | NF Ent: {row['nf_b_entrada']} (R$ {fmt_ptbr(row['valor_total_avaria'], 2)})") for _, row in df_bx_table.iterrows()]
                if st.session_state.pop("_limpar_selecao_baixa_editada", False):
                    st.session_state["sel_baixa_gerenciar_edicao"] = None
                if opcoes_baixas_editar:
                    baixa_selecionada_ed = st.selectbox(
                        "Selecione a Baixa para Editar ou Excluir",
                        options=opcoes_baixas_editar,
                        format_func=lambda x: x[1],
                        index=None,
                        placeholder="Selecione uma baixa",
                        key="sel_baixa_gerenciar_edicao",
                    )
                    if baixa_selecionada_ed:
                        id_bx_atual = baixa_selecionada_ed[0]
                        reg_bx_atual = df_bx_table[df_bx_table["id"] == id_bx_atual].iloc[0]

                        with st.form("form_edicao_baixa_avaria", enter_to_submit=False):
                            st.markdown(f"**Editando Baixa (Ref: {reg_bx_atual['ref_bon_transferen']} - NF Entrada Atual: {reg_bx_atual['nf_b_entrada']})**")
                            col_eb1, col_eb2, col_eb3 = st.columns(3)
                            with col_eb1:
                                lista_lojas_eb = ["LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
                                idx_l_eb = lista_lojas_eb.index(reg_bx_atual["loja_baixa"]) if reg_bx_atual["loja_baixa"] in lista_lojas_eb else 0
                                nova_loja_bx = st.selectbox("Loja da Baixa", lista_lojas_eb, index=idx_l_eb)
                                notas_disponiveis_edicao = [item["nf_entrada"] for item in notas_com_saldo_ativa]
                                if reg_bx_atual["nf_b_entrada"] not in notas_disponiveis_edicao:
                                    notas_disponiveis_edicao.insert(0, reg_bx_atual["nf_b_entrada"])
                                idx_nf_atual = notas_disponiveis_edicao.index(reg_bx_atual["nf_b_entrada"]) if reg_bx_atual["nf_b_entrada"] in notas_disponiveis_edicao else 0
                                nova_nf_b_entrada = st.selectbox("NF de B. ENTRADA", options=notas_disponiveis_edicao, index=idx_nf_atual)
                            with col_eb2:
                                opcoes_transf_ref_ed = [item["nf_entrada"] for item in notas_transf_ativa] if notas_transf_ativa else [reg_bx_atual["ref_bon_transferen"]]
                                if reg_bx_atual["ref_bon_transferen"] not in opcoes_transf_ref_ed:
                                    opcoes_transf_ref_ed.insert(0, reg_bx_atual["ref_bon_transferen"])
                                idx_ref_atual = opcoes_transf_ref_ed.index(reg_bx_atual["ref_bon_transferen"]) if reg_bx_atual["ref_bon_transferen"] in opcoes_transf_ref_ed else 0
                                novo_ref_bx = st.selectbox("Ref. Bon. transferen", options=opcoes_transf_ref_ed, index=idx_ref_atual)
                                
                                novo_prod_bx = st.text_input("Produto Hortifrúti", value=reg_bx_atual["produto_hortifruti"])
                            with col_eb3:
                                novo_qtd_bx_str = st.text_input("Qtd (kg/cx)", value=str(reg_bx_atual["quantidade_kg_cx"]).replace(".", ","))
                                novo_val_bx_str = st.text_input("Valor Total Avaria (R$)", value=str(reg_bx_atual["valor_total_avaria"]).replace(".", ","))

                            novo_anexo_bx_up = st.file_uploader("Substituir NF da Baixa (Opcional)", type=["pdf", "png", "jpg", "jpeg"])
                            col_bnt_bx1, col_bnt_bx2 = st.columns(2)
                            with col_bnt_bx1: salvar_alt_bx = st.form_submit_button("💾 Salvar Alterações da Baixa", type="primary")
                            with col_bnt_bx2: excluir_bx_btn = st.form_submit_button("🗑️ Excluir Registo de Baixa", type="secondary")

                            if salvar_alt_bx:
                                with spinner_supernova("Atualizando baixa..."):
                                    conn_up_bx, db_t_upbx = get_db_connection()
                                    try:
                                        q_f_ed = parse_float_ptbr(novo_qtd_bx_str) if novo_qtd_bx_str else float(reg_bx_atual["quantidade_kg_cx"])
                                        v_f_ed = parse_float_ptbr(novo_val_bx_str) if novo_val_bx_str else float(reg_bx_atual["valor_total_avaria"])

                                        path_nf_bx_ed = reg_bx_atual.get("nf_baixa", "")
                                        b64_nf_bx_ed = reg_bx_atual.get("nf_baixa_b64", "")
                                        bytes_bx_up = None
                                        if novo_anexo_bx_up:
                                            caminho_absoluto_bx_ed, path_nf_bx_ed = _caminho_upload_seguro(
                                                f"NF_BAIXA_EDIT_{novo_ref_bx}",
                                                novo_anexo_bx_up.name,
                                            )
                                            bytes_bx_up = novo_anexo_bx_up.getbuffer()
                                            with open(caminho_absoluto_bx_ed, "wb") as f_out:
                                                f_out.write(bytes_bx_up)
                                            b64_nf_bx_ed = base64.b64encode(bytes_bx_up).decode("utf-8")

                                        nf_ent_ed_limpa = str(nova_nf_b_entrada).strip()
                                        nf_ent_ant_limpa = str(reg_bx_atual["nf_b_entrada"]).strip()
                                        v_f_ed = _r2(v_f_ed)
                                        val_orig_ed = float(orig_por_nf.get(nf_ent_ed_limpa, 0.0))
                                        ja_baixado_ed = float(total_baixado_global_por_nf.get(nf_ent_ed_limpa, 0.0))
                                        if nf_ent_ed_limpa == nf_ent_ant_limpa:
                                            # tira o valor antigo desta baixa antes de somar o valor novo
                                            ja_baixado_ed = max(0.0, ja_baixado_ed - float(reg_bx_atual["valor_total_avaria"]))

                                        novo_saldo_restante_ed = _r2(max(0.0, val_orig_ed - (ja_baixado_ed + v_f_ed)))
                                        saldo_disp_edit = _r2(max(0.0, val_orig_ed - ja_baixado_ed))

                                        reg_id_bx = int(id_bx_atual) if db_t_upbx == "postgres" else id_bx_atual
                                        cur_up_bx = conn_up_bx.cursor()
                                        if db_t_upbx == "postgres":
                                            cur_up_bx.execute(
                                                """
                                                UPDATE baixas_avarias
                                                SET loja_baixa = %s,
                                                    ref_bon_transferen = %s,
                                                    nf_baixa = %s,
                                                    nf_baixa_b64 = %s,
                                                    nf_b_entrada = %s,
                                                    produto_hortifruti = %s,
                                                    quantidade_kg_cx = %s,
                                                    valor_total_avaria = %s,
                                                    saldo_restante_nota = %s,
                                                    saldo_total_disponivel = %s
                                                WHERE id = %s
                                                """,
                                                (str(nova_loja_bx), str(novo_ref_bx).strip(), str(path_nf_bx_ed), str(b64_nf_bx_ed), nf_ent_ed_limpa, str(novo_prod_bx), float(q_f_ed), float(v_f_ed), float(novo_saldo_restante_ed), float(saldo_disp_edit), reg_id_bx)
                                            )
                                        else:
                                            cur_up_bx.execute(
                                                """
                                                UPDATE baixas_avarias
                                                SET loja_baixa = ?,
                                                    ref_bon_transferen = ?,
                                                    nf_baixa = ?,
                                                    nf_baixa_b64 = ?,
                                                    nf_b_entrada = ?,
                                                    produto_hortifruti = ?,
                                                    quantidade_kg_cx = ?,
                                                    valor_total_avaria = ?,
                                                    saldo_restante_nota = ?,
                                                    saldo_total_disponivel = ?
                                                WHERE id = ?
                                                """,
                                                (str(nova_loja_bx), str(novo_ref_bx).strip(), str(path_nf_bx_ed), str(b64_nf_bx_ed), nf_ent_ed_limpa, str(novo_prod_bx), float(q_f_ed), float(v_f_ed), float(novo_saldo_restante_ed), float(saldo_disp_edit), reg_id_bx)
                                            )

                                        conn_up_bx.commit()
                                        _carregar_baixas_avarias_cached.clear()
                                        _carregar_dados_baixa_operacional_cached.clear()
                                        _carregar_bonificacoes_cached.clear()
                                        _limpar_cache_bi()
                                        link_anexo_baixa_atualizado = None
                                        erro_anexo_baixa_atualizado = None
                                        if novo_anexo_bx_up and bytes_bx_up:
                                            link_anexo_baixa_atualizado, erro_anexo_baixa_atualizado = enviar_anexo_google_drive(
                                                f"Baixa_Avaria_EDIT_{novo_ref_bx}_{novo_anexo_bx_up.name}",
                                                bytes_bx_up,
                                                getattr(novo_anexo_bx_up, "type", None),
                                            )
                                        # Situação REAL depois do commit, lida direto do banco
                                        _orig_real, _usado_real, _saldo_real, _cad_real = saldo_real_nf_no_banco(conn_up_bx, db_t_upbx, nf_ent_ed_limpa)
                                        _status_real = status_nota_entrada(_orig_real, _usado_real, _cad_real)
                                        _linha_nf_anterior_saldo = ""
                                        if nf_ent_ant_limpa != nf_ent_ed_limpa:
                                            _o2, _u2, _s2, _c2 = saldo_real_nf_no_banco(conn_up_bx, db_t_upbx, nf_ent_ant_limpa)
                                            _linha_nf_anterior_saldo = f"Saldo da nota anterior ({nf_ent_ant_limpa}) após a edição: R$ {fmt_ptbr(_s2, 2)}\n"
                                        _msg_baixa_atualizada = (
                                            "✏️ *ATUALIZAÇÃO DE BAIXA DE AVARIA*\n"
                                            f"Nota de transferência de bonificação utilizada: {novo_ref_bx}\n"
                                            f"Nota de entrada de bonificação anterior: {reg_bx_atual['nf_b_entrada']}\n"
                                            f"Nota de entrada de bonificação atual: {nf_ent_ed_limpa}\n"
                                            f"Loja: {nova_loja_bx}\nProduto: {rotulo_produto_chat(novo_prod_bx)}\n"
                                            f"Quantidade: {fmt_ptbr(q_f_ed, 3)} kg/cx\n"
                                            f"Valor anterior desta baixa: R$ {fmt_ptbr(reg_bx_atual['valor_total_avaria'], 2)}\n"
                                            f"Valor utilizado do saldo (novo): R$ {fmt_ptbr(v_f_ed, 2)}\n"
                                            f"Saldo original da nota {nf_ent_ed_limpa}: R$ {fmt_ptbr(_orig_real, 2)}\n"
                                            f"Total utilizado da nota (todas as baixas): R$ {fmt_ptbr(_usado_real, 2)}\n"
                                            f"{bloco_saldo_chat('Saldo disponível após a edição', _orig_real, _usado_real, _cad_real)}\n"
                                            f"{_linha_nf_anterior_saldo}"
                                            f"Data da atualização: {datetime.now(ZoneInfo('America/Manaus')).strftime('%d/%m/%Y %H:%M:%S')}\n"
                                            f"Atualizado por: {user_info['nome']}"
                                        )
                                        if link_anexo_baixa_atualizado:
                                            _msg_baixa_atualizada += f"\n\n📎 Novo anexo da baixa no Drive: {link_anexo_baixa_atualizado}"
                                        _chat_baixa_atualizada_ok = enviar_notificacao_google_chat(
                                            _msg_baixa_atualizada,
                                            thread_key=_thread_key_google_chat("bonificacao", nf_ent_ed_limpa),
                                        )
                                        if _chat_baixa_atualizada_ok:
                                            st.success("Baixa atualizada e aviso enviado ao Google Chat oficial.")
                                        else:
                                            st.warning("Baixa atualizada, mas o Google Chat oficial não confirmou o envio. Confira os Logs.")
                                        if erro_anexo_baixa_atualizado:
                                            st.warning("O anexo novo foi salvo no registro, mas não foi enviado ao Drive.")
                                        st.session_state["_limpar_selecao_baixa_editada"] = True
                                        st.rerun()
                                    except Exception as e:
                                        conn_up_bx.rollback()
                                        st.error(f"Erro ao atualizar baixa: {e}")
                                    finally:
                                        conn_up_bx.close()

                            if excluir_bx_btn:
                                with spinner_supernova("Excluindo baixa..."):
                                    conn_del_bx, db_td_bx = get_db_connection()
                                    try:
                                        cur_delbx = conn_del_bx.cursor()
                                        cur_delbx.execute(
                                            "DELETE FROM baixas_avarias WHERE id = %s" if db_td_bx == "postgres" else "DELETE FROM baixas_avarias WHERE id = ?",
                                            (int(id_bx_atual) if db_td_bx == "postgres" else id_bx_atual,)
                                        )
                                        conn_del_bx.commit()
                                        _carregar_baixas_avarias_cached.clear()
                                        _carregar_dados_baixa_operacional_cached.clear()
                                        _carregar_bonificacoes_cached.clear()
                                        _limpar_cache_bi()
                                        st.success("Baixa excluída com sucesso!")
                                        st.session_state["_limpar_selecao_baixa_editada"] = True
                                        st.rerun()
                                    except Exception as e:
                                        conn_del_bx.rollback()
                                        st.error(f"Erro ao excluir baixa: {e}")
                                    finally:
                                        conn_del_bx.close()
        else:
            st.info("Nenhum registo de baixa encontrado.")

    elif menu == "Relatórios & Gráficos" and is_admin:
        with spinner_supernova("Carregando relatórios e BI..."):
            st.title("📊 Relatórios & Business Intelligence (BI) Executive")
        aba_bi = st.radio("Área do BI", [
            "📋 BI de Recebimento de Cargas",
            "📈 BI Bonificações, Transferências & Prevenção de Perdas",
            "🔄 BI Troca por Troca"
        ], horizontal=True, key="bi_area_selecionada")

        if aba_bi == "📋 BI de Recebimento de Cargas":
            inicio_carga_bi = time_module.perf_counter()
            df_roms_opcoes, df_itens_opcoes = _carregar_bi_recebimento_cached()
            duracao_carga_bi = time_module.perf_counter() - inicio_carga_bi
            st.caption(f"Leitura das opções do BI: {duracao_carga_bi:.2f} s.")
            if df_roms_opcoes.empty or df_itens_opcoes.empty:
                st.warning("Ainda não existem dados de recebimento cadastrados.")
            else:
                def _opcoes_romaneio(tipo):
                    return df_roms_opcoes.loc[df_roms_opcoes["tipo"] == tipo, "valor"].dropna().astype(str)

                datas_romaneio = pd.to_datetime(
                    _opcoes_romaneio("data").str.split(" ").str[0],
                    format="%d/%m/%Y",
                    errors="coerce",
                )

                st.markdown("### 🔍 Filtros da Análise Gerencial (Período Livre)")
                col_f0, col_f1, col_f2, col_f3, col_f4, col_f5, col_f6 = st.columns([1.2, 1, 1, 1, 1, 1, 1])
                with col_f0:
                    lista_tipos_op_bi = ["TODOS OS TIPOS", "Compra", "Bonificação", "Transferência", "Transferência/Bonificação", "Troca por Troca"]
                    tipo_op_bi_sel = st.selectbox("Tipo de Operação", options=lista_tipos_op_bi, index=0, key="rel_filter_tipo_op")
                lojas_disponiveis = sorted(set(_opcoes_romaneio("loja")).union(_opcoes_romaneio("destino")))
                with col_f1: loja_sel = st.selectbox("Filtrar por Loja", ["TODAS AS LOJAS"] + lojas_disponiveis, placeholder="", key="rel_filter_loja")
                with col_f2: prod_sel = st.selectbox("Filtrar por Produto", ["TODOS OS PRODUTOS"] + df_itens_opcoes["produto"].dropna().astype(str).tolist(), placeholder="", key="rel_filter_prod")
                with col_f3:
                    dt_min = datas_romaneio.min() if not datas_romaneio.isna().all() else datetime(1900, 1, 1).date()
                    dt_inicio = seletor_data_unificado("Data Início", "bi_ini")
                with col_f4:
                    dt_max = datas_romaneio.max() if not datas_romaneio.isna().all() else datetime.now(ZoneInfo("America/Manaus"))
                    dt_fim = seletor_data_unificado("Data Fim", "bi_fim")
                with col_f5:
                    fornecedores_bi = ["TODOS OS FORNECEDORES"] + sorted(_opcoes_romaneio("fornecedor").loc[lambda x: x.str.strip() != ""].unique().tolist())
                    fornecedor_bi_sel = st.selectbox("Fornecedor", fornecedores_bi, key="rel_filter_fornecedor")
                with col_f6:
                    conferentes_bi = ["TODOS OS CONFERENTES"] + sorted(_opcoes_romaneio("conferente").loc[lambda x: x.str.strip() != ""].unique().tolist())
                    conferente_bi_sel = st.selectbox("Conferente", conferentes_bi, key="rel_filter_conferente")
                gerar_grafico_recebimento = _bi_grafico_solicitado(
                    "bi_recebimento",
                    (tipo_op_bi_sel, loja_sel, prod_sel, dt_inicio, dt_fim, fornecedor_bi_sel, conferente_bi_sel),
                )

                filtros_recebimento = (
                    tipo_op_bi_sel, loja_sel, prod_sel, dt_inicio, dt_fim,
                    fornecedor_bi_sel, conferente_bi_sel,
                )
                df_filtrado, df_bx_periodo = _consultar_dados_recebimento_bi(filtros_recebimento)
                df_filtrado["data_dt"] = pd.to_datetime(
                    df_filtrado["data_recebimento"].str.split(" ").str[0],
                    format="%d/%m/%Y",
                    errors="coerce",
                )

                if df_filtrado.empty:
                    st.info("Nenhum registo encontrado para os filtros selecionados.")
                else:
                    st.markdown("---")
                    st.subheader("📊 Indicadores Principais & Análise por Operação (KPIs no Período)")
                    tot_recebido = float(df_filtrado['valor_total'].sum())
                    num_roms = df_filtrado['numero_romaneio'].nunique()
                    val_troca = float(df_filtrado[df_filtrado['tipo_operacao'].str.contains("Troca por Troca", case=False, na=False)]['valor_total'].sum())
                    val_transf = float(df_filtrado[df_filtrado['tipo_operacao'].str.contains("Transferência", case=False, na=False)]['valor_total'].sum())
                    qtd_total_bi = float(df_filtrado["quantidade"].sum())
                    valor_medio_rom_bi = float(df_filtrado.groupby("numero_romaneio")["valor_total"].sum().mean()) if num_roms else 0.0
                    rom_pendentes_bi = int(df_filtrado[df_filtrado["status_nota"].fillna("").astype(str).str.contains("pendente", case=False)]["numero_romaneio"].nunique())

                    val_perdas_evitadas = float(df_bx_periodo['valor_total_avaria'].sum()) if not df_bx_periodo.empty else 0.0

                    kpi1, kpi2, kpi3, kpi4, kpi5, kpi6, kpi7 = st.columns(7)
                    kpi1.metric("Valor Total Recebido", f"R$ {fmt_ptbr(tot_recebido, 2)}")
                    kpi2.metric("Entradas no Período", f"{num_roms} romaneios")
                    kpi3.metric("Total Transferências", f"R$ {fmt_ptbr(val_transf, 2)}")
                    kpi4.metric("Total Troca por Troca", f"R$ {fmt_ptbr(val_troca, 2)}")
                    kpi5.metric("Perdas Evitadas", f"R$ {fmt_ptbr(val_perdas_evitadas, 2)}", delta="Economia", delta_color="normal")
                    kpi6.metric("Quantidade / Peso", fmt_ptbr(qtd_total_bi, 2))
                    kpi7.metric("Romaneios Pendentes", str(rom_pendentes_bi))
                    st.caption(f"Valor médio por romaneio no filtro: R$ {fmt_ptbr(valor_medio_rom_bi, 2)}")

                    if gerar_grafico_recebimento:
                        st.markdown("---")
                        st.subheader("📊 Valor recebido por loja e tipo de operação")
                        resumo_grafico = (
                            df_filtrado.groupby(["loja", "tipo_operacao"], dropna=False)["valor_total"]
                            .sum()
                            .reset_index()
                        )
                        fig_resumo = px.bar(
                            resumo_grafico,
                            x="loja",
                            y="valor_total",
                            color="tipo_operacao",
                            barmode="group",
                            labels={"loja": "Loja", "valor_total": "Valor total (R$)", "tipo_operacao": "Operação"},
                        )
                        st.plotly_chart(fig_resumo, use_container_width=True)

                    st.markdown("---")
                    st.subheader("📑 Consolidação por Loja, Operação e Fornecedor")
                    filtros_consolidacao = filtros_recebimento
                    _, total_consolidacao = _consultar_consolidacao_recebimento_bi(
                        filtros_consolidacao, 1, 0, contar=True,
                    )
                    limite_consolidacao, offset_consolidacao = _controles_paginacao_bi(
                        "bi_resumo_consolidado",
                        total_consolidacao,
                        filtros_consolidacao,
                    )
                    resumo_bi, _ = _consultar_consolidacao_recebimento_bi(
                        filtros_consolidacao,
                        limite_consolidacao,
                        offset_consolidacao,
                    )
                    st.dataframe(resumo_bi, use_container_width=True, hide_index=True)
                    st.download_button(
                        label="📥 Descarregar Relatório Consolidado (Excel / CSV)",
                        data=_bi_csv_cached(df_filtrado),
                        file_name=f"Relatorio_Hortifruti_HortiControl_{datetime.now(ZoneInfo('America/Manaus')).strftime('%Y%m%d')}.csv",
                        mime="text/csv", type="primary", key="btn_download_csv_relatorio"
                    )

        if aba_bi == "📈 BI Bonificações, Transferências & Prevenção de Perdas":
            inicio_carga_bi = time_module.perf_counter()
            df_lojas_opcoes, df_produtos_opcoes = _carregar_bi_bonificacoes_cached()
            duracao_carga_bi = time_module.perf_counter() - inicio_carga_bi
            st.caption(f"Leitura das opções do BI de bonificações: {duracao_carga_bi:.2f} s.")
            st.subheader("📈 Análise Executiva de Bonificações, Transferências & Prevenção de Perdas")
            st.markdown("Visão consolidada para a alta gerência sobre a **eficiência do processo de conferência, bonificação e aproveitamento de avarias** para a saúde financeira do supermercado.")
            with st.expander("🔍 Filtros Avançados para Apresentação à Liderança", expanded=True):
                col_bi_f1, col_bi_f2, col_bi_f3, col_bi_f4 = st.columns(4)
                todas_lojas_bi = df_lojas_opcoes["valor"].dropna().astype(str).tolist()
                with col_bi_f1: bi_loja_sel = st.selectbox("Filtrar por Loja", ["TODAS AS LOJAS"] + todas_lojas_bi, key="bi_sel_loja")
                todos_prods_bi = df_produtos_opcoes["valor"].dropna().astype(str).tolist()
                with col_bi_f2: bi_prod_sel = st.selectbox("Filtrar por Produto", ["TODOS OS PRODUTOS"] + todos_prods_bi, key="bi_sel_prod")
                with col_bi_f3: bi_tipo_sel = st.selectbox("Tipo de Operação Bonificada", ["TODOS", "Bonificação", "Transferência de Bonificação"], key="bi_sel_tipo")
                with col_bi_f4: bi_periodo = st.selectbox("Período de Análise", ["Todo o Histórico", "Últimos 30 dias", "Últimos 90 dias", "Ano Atual"], key="bi_sel_periodo")
            gerar_grafico_bonificacoes = _bi_grafico_solicitado(
                "bi_bonificacoes",
                (bi_loja_sel, bi_prod_sel, bi_tipo_sel, bi_periodo),
            )

            df_b_sub, df_bx_sub = _consultar_dados_bonificacoes_bi(
                (bi_loja_sel, bi_prod_sel, bi_tipo_sel, bi_periodo)
            )
            if not df_b_sub.empty:
                df_b_sub["data_dt"] = pd.to_datetime(df_b_sub["data_entrada"].str.split(" ").str[0], format="%d/%m/%Y", errors="coerce")
            if not df_bx_sub.empty:
                df_bx_sub["data_dt"] = pd.to_datetime(df_bx_sub["data_baixa"].str.split(" ").str[0], format="%d/%m/%Y", errors="coerce")

            v_tot_bonf = float(df_b_sub[df_b_sub.get('tipo_bonificacao', 'Bonificação') == 'Bonificação']['valor_bonificacao'].sum()) if not df_b_sub.empty else 0.0
            v_tot_transf = float(df_b_sub[df_b_sub.get('tipo_bonificacao', 'Bonificação') == 'Transferência de Bonificação']['valor_bonificacao'].sum()) if not df_b_sub.empty else 0.0
            v_tot_entradas = float(df_b_sub['valor_bonificacao'].sum()) if not df_b_sub.empty else 0.0
            v_tot_avarias_salvas = float(df_bx_sub['valor_total_avaria'].sum()) if not df_bx_sub.empty else 0.0
            taxa_cobertura = float((v_tot_avarias_salvas / v_tot_entradas * 100)) if v_tot_entradas > 0 else 0.0
            v_saldo_remanescente = float(max(0.0, v_tot_entradas - v_tot_avarias_salvas))

            st.markdown("---")
            st.markdown("### 🏆 Painel de Impacto Executivo")
            kpi_e1, kpi_e2, kpi_e3, kpi_e4, kpi_e5 = st.columns(5)
            kpi_e1.metric("1. Entradas Bonificadas", f"R$ {fmt_ptbr(v_tot_bonf, 2)}")
            kpi_e2.metric("2. Transferências", f"R$ {fmt_ptbr(v_tot_transf, 2)}")
            kpi_e3.metric("3. Perdas Evitadas (Avarias)", f"R$ {fmt_ptbr(v_tot_avarias_salvas, 2)}", delta=f"{fmt_ptbr(v_tot_avarias_salvas, 2)} Salvos", delta_color="normal")
            kpi_e4.metric("4. Taxa de Cobertura", f"{fmt_ptbr(taxa_cobertura, 2)}%")
            kpi_e5.metric("5. Saldo Remanescente", f"R$ {fmt_ptbr(v_saldo_remanescente, 2)}")

            st.markdown(f"""
            <div style="background: rgba(46, 125, 50, 0.25); border: 1px solid #4CAF50; border-radius: 8px; padding: 12px 18px; margin: 15px 0;">
                <span style="color: #81C784; font-weight: bold; font-size: 15px;">🛡️ Mensagem para Liderança:</span>
                <span style="color: #FFFFFF; font-size: 14px;"> O processo de acompanhamento de bonificações já garantiu uma <b>recuperação direta de R$ <span style="color: #FFF; font-weight: bold;">{fmt_ptbr(v_tot_avarias_salvas, 2)}</span> em avarias que seriam registradas como prejuízo líquido direto para a empresa.</b></span>
            </div>
            """, unsafe_allow_html=True)

            if gerar_grafico_bonificacoes:
                st.markdown("---")
                st.markdown("### 📊 Valores de bonificação por loja")
                if not df_b_sub.empty:
                    resumo_bonificacoes = (
                        df_b_sub.groupby(["loja", "tipo_bonificacao"], dropna=False)["valor_bonificacao"]
                        .sum()
                        .reset_index()
                    )
                    fig_bonificacoes = px.bar(
                        resumo_bonificacoes,
                        x="loja",
                        y="valor_bonificacao",
                        color="tipo_bonificacao",
                        barmode="group",
                        labels={"loja": "Loja", "valor_bonificacao": "Valor (R$)", "tipo_bonificacao": "Tipo"},
                    )
                    st.plotly_chart(fig_bonificacoes, use_container_width=True)
                else:
                    st.info("Não há bonificações para os filtros selecionados.")

            st.markdown("---")
            metrics_dict = {
                "tot_bonf": v_tot_bonf, "tot_transf": v_tot_transf,
                "tot_avaria": v_tot_avarias_salvas, "taxa_cobertura": taxa_cobertura,
                "saldo_restante": v_saldo_remanescente
            }
            col_pdf_bi1, col_pdf_bi2 = st.columns([3, 1])
            with col_pdf_bi1:
                st.markdown("Gere o PDF executivo apenas quando precisar baixá-lo.")
            with col_pdf_bi2:
                if st.button("🧾 Gerar PDF Executivo", key="btn_gerar_executivo_bi"):
                    inicio_pdf_bi = time_module.perf_counter()
                    with st.spinner("Gerando relatório executivo..."):
                        st.session_state["bi_pdf_executivo"] = {
                            "filtros": json.dumps(
                                [str(bi_loja_sel), str(bi_prod_sel), str(bi_tipo_sel), str(bi_periodo)],
                                ensure_ascii=False,
                            ),
                            "bytes": gerar_pdf_relatorio_gerencial_bi(metrics_dict, df_b_sub, df_bx_sub),
                        }
                    print(f"[PERF] Geração do PDF BI: {(time_module.perf_counter() - inicio_pdf_bi) * 1000:.0f} ms")
                    st.rerun()
                estado_pdf_bi = st.session_state.get("bi_pdf_executivo")
                filtros_pdf_bi = json.dumps(
                    [str(bi_loja_sel), str(bi_prod_sel), str(bi_tipo_sel), str(bi_periodo)],
                    ensure_ascii=False,
                )
                if estado_pdf_bi and estado_pdf_bi.get("filtros") == filtros_pdf_bi:
                    st.download_button(
                        label="📥 Baixar PDF Executivo",
                        data=estado_pdf_bi["bytes"],
                        file_name=f"Relatorio_Executivo_Lideranca_HortiControl_{datetime.now(ZoneInfo('America/Manaus')).strftime('%Y%m%d_%H%M')}.pdf",
                        mime="application/pdf",
                        type="primary",
                        key="btn_download_executivo_bi",
                    )

        if aba_bi == "🔄 BI Troca por Troca":
            inicio_carga_bi = time_module.perf_counter()
            df_trocas_opcoes = _carregar_bi_trocas_cached()
            duracao_carga_bi = time_module.perf_counter() - inicio_carga_bi
            st.caption(f"Leitura das opções do BI de trocas: {duracao_carga_bi:.2f} s.")
            st.subheader("🔄 Análise Gerencial — Troca por Troca de Avarias")
            if df_trocas_opcoes.empty:
                st.info("Ainda não existem registros de Troca por Troca para analisar.")
            else:
                _troca_lojas = ["TODAS AS LOJAS"] + sorted(df_trocas_opcoes["setor_loja"].fillna("").astype(str).loc[lambda x: x.str.strip() != ""].unique().tolist())
                _troca_forns = ["TODOS OS FORNECEDORES"] + sorted(df_trocas_opcoes["fornecedor"].fillna("").astype(str).loc[lambda x: x.str.strip() != ""].unique().tolist())
                _troca_status = ["TODOS OS STATUS"] + sorted(df_trocas_opcoes["status"].fillna("Troca pendente").astype(str).unique().tolist())
                _tf1, _tf2, _tf3, _tf4 = st.columns(4)
                with _tf1: _t_loja_sel = st.selectbox("Loja / Setor", _troca_lojas, key="bi_troca_loja")
                with _tf2: _t_forn_sel = st.selectbox("Fornecedor", _troca_forns, key="bi_troca_forn")
                with _tf3: _t_status_sel = st.selectbox("Status da Troca", _troca_status, key="bi_troca_status")
                with _tf4: _t_periodo_sel = st.selectbox("Período", ["Todo o histórico", "Últimos 30 dias", "Últimos 90 dias", "Ano atual"], key="bi_troca_periodo")
                gerar_grafico_trocas = _bi_grafico_solicitado(
                    "bi_trocas",
                    (_t_loja_sel, _t_forn_sel, _t_status_sel, _t_periodo_sel),
                )
                df_trocas_bi, _qtd_troca_bi = _consultar_dados_trocas_bi(
                    (_t_loja_sel, _t_forn_sel, _t_status_sel, _t_periodo_sel)
                )
                if df_trocas_bi.empty:
                    st.info("Nenhuma troca encontrada com os filtros selecionados.")
                else:
                    _num_troca_bi = int(df_trocas_bi["id"].nunique())
                    _forn_troca_bi = int(df_trocas_bi["fornecedor"].nunique())
                    _pend_troca_bi = int(df_trocas_bi["status"].fillna("Troca pendente").str.contains("pendente", case=False).sum())
                    _km1, _km2, _km3, _km4 = st.columns(4)
                    _km1.metric("Trocas registradas", _num_troca_bi)
                    _km2.metric("Produtos / Quantidade", fmt_ptbr(_qtd_troca_bi, 2))
                    _km3.metric("Fornecedores envolvidos", _forn_troca_bi)
                    _km4.metric("Trocas pendentes", _pend_troca_bi)
                    if gerar_grafico_trocas:
                        st.markdown("---")
                        st.markdown("#### Quantidade de trocas por loja")
                        resumo_trocas = (
                            df_trocas_bi.groupby("setor_loja")["id"]
                            .nunique()
                            .reset_index(name="Trocas")
                            .sort_values("Trocas", ascending=False)
                        )
                        st.plotly_chart(
                            px.bar(
                                resumo_trocas,
                                x="setor_loja",
                                y="Trocas",
                                labels={"setor_loja": "Loja / Setor"},
                            ),
                            use_container_width=True,
                        )
                    st.markdown("#### Relação de controles de Troca por Troca")
                    _troca_tabela_bi = df_trocas_bi[["numero_controle", "data_operacao", "setor_loja", "fornecedor", "conferente", "status"]].rename(columns={"numero_controle":"Controle", "data_operacao":"Data", "setor_loja":"Loja / Setor", "fornecedor":"Fornecedor", "conferente":"Responsável", "status":"Status"})
                    _mostrar_tabela_paginada(_troca_tabela_bi, "bi_trocas_controles", "Controles de troca")
                    st.download_button("📥 Exportar análise de Troca por Troca (CSV)", data=_bi_csv_cached(df_trocas_bi), file_name=f"BI_Troca_por_Troca_{datetime.now(ZoneInfo('America/Manaus')).strftime('%Y%m%d')}.csv", mime="text/csv", key="bi_export_trocas")

    elif menu == "Gerenciar Cadastros (Produtos)" and is_admin:
        with spinner_supernova("Carregando cadastros..."):
            st.title("🛒 Gerenciamento e Cadastro (Produtos & Fornecedores)")
        tab_prod, tab_forn = st.tabs(["📦 Cadastro de Produtos", "🏢 Cadastro de Fornecedores"])
        with tab_prod:
            if "prod_form_suf" not in st.session_state:
                st.session_state["prod_form_suf"] = 0
            pf_suf = st.session_state["prod_form_suf"]
            with st.expander("➕ Cadastrar Novo Produto", expanded=False):
                with st.form(f"cad_prod_form_{pf_suf}", clear_on_submit=False, enter_to_submit=False):
                    col_cp1, col_cp2, col_cp3, col_cp4 = st.columns([2, 2, 3, 1.5])
                    with col_cp1: cod_prod_input = st.text_input("Código do Produto", placeholder="", key=f"cp_cod_{pf_suf}")
                    with col_cp2: cod_bar_input = st.text_input("Código de Barras", placeholder="", key=f"cp_bar_{pf_suf}")
                    with col_cp3: nome_p = st.text_input("Nome do Produto *", placeholder="", key=f"cp_nome_{pf_suf}")
                    
                    if st.form_submit_button("➕ Cadastrar Produto", type="primary"):
                        if not nome_p.strip(): st.error("O Nome é obrigatório.")
                        else:
                            with spinner_supernova("Cadastrando produto..."):
                                conn, db_type = get_db_connection()
                                try:
                                    cursor = conn.cursor()
                                    cursor.execute("INSERT INTO produtos (codigo_barras, codigo_produto, nome, unidade_padrao) VALUES (%s, %s, %s, %s)" if db_type == "postgres" else "INSERT INTO produtos (codigo_barras, codigo_produto, nome, unidade_padrao) VALUES (?, ?, ?, ?)", (cod_bar_input.strip() if cod_bar_input else None, cod_prod_input.strip() if cod_prod_input else None, nome_p.strip().upper(), "KG"))
                                    conn.commit()
                                    carregar_produtos_cached.clear()
                                    _limpar_cache_bi()
                                    st.session_state["prod_form_suf"] += 1
                                    st.success("Cadastrado com sucesso!")
                                    st.rerun()
                                except Exception as e:
                                    conn.rollback()
                                    st.error(f"Erro: {e}")
                                finally:
                                    conn.close()
            st.markdown("---")
            produtos_cadastrados = carregar_produtos_cached()

            if produtos_cadastrados:
                produtos_com_id_ajustado = [(i, p[1], p[0], p[2], p[3]) for i, p in enumerate(produtos_cadastrados, 1)]
                df_produtos = pd.DataFrame(produtos_com_id_ajustado, columns=["ID", "Código de Barras", "Código do Produto", "Nome do Produto", "Unidade Padrão"])
                
                conn_p_pdf, _ = get_db_connection()
                try:
                    cur_pp = conn_p_pdf.cursor()
                    cur_pp.execute("SELECT id, codigo_barras, codigo_produto, nome, unidade_padrao FROM produtos ORDER BY id DESC")
                    prods_full_pdf = cur_pp.fetchall()
                finally:
                    conn_p_pdf.close()

                st.download_button(
                    label="📥 Descarregar Relatório de Produtos em PDF",
                    data=gerar_pdf_produtos(prods_full_pdf),
                    file_name=f"Relatorio_Produtos_HortiControl_{datetime.now(ZoneInfo('America/Manaus')).strftime('%Y%m%d')}.pdf",
                    mime="application/pdf", type="primary"
                )
                st.markdown("")
                st.dataframe(df_produtos[["ID", "Código do Produto", "Código de Barras", "Nome do Produto", "Unidade Padrão"]], use_container_width=True, hide_index=True, height=250)

                st.markdown("### ✏️ Editar ou Excluir Produto")
                conn_p_ed, db_tped = get_db_connection()
                try:
                    cur_pe = conn_p_ed.cursor()
                    cur_pe.execute("SELECT id, nome, codigo_produto FROM produtos ORDER BY id DESC")
                    prods_para_edit = cur_pe.fetchall()
                finally:
                    conn_p_ed.close()

                opcoes_edit_prod = [(p[0], f"{p[1]} (Cód: {p[2] or 'S/Cód'})") for p in prods_para_edit]
                prod_sel_ed = st.selectbox("Selecione o produto para editar ou excluir", options=opcoes_edit_prod, format_func=lambda x: x[1], key="sel_prod_editar")
                if prod_sel_ed:
                    id_p_ed = prod_sel_ed[0]
                    conn_p_det, db_tp_det = get_db_connection()
                    try:
                        cur_pd = conn_p_det.cursor()
                        r_id_pd = int(id_p_ed) if db_tp_det == "postgres" else id_p_ed
                        cur_pd.execute("SELECT codigo_barras, codigo_produto, nome, unidade_padrao FROM produtos WHERE id = %s" if db_tp_det == "postgres" else "SELECT codigo_barras, codigo_produto, nome, unidade_padrao FROM produtos WHERE id = ?", (r_id_pd,))
                        dados_p_atual = cur_pd.fetchone()
                    finally:
                        conn_p_det.close()

                    if dados_p_atual:
                        with st.form("form_edit_produto", enter_to_submit=False):
                            ep_cod_bar = st.text_input("Código de Barras", value=dados_p_atual[0] or "")
                            ep_cod_prod = st.text_input("Código do Produto", value=dados_p_atual[1] or "")
                            ep_nome = st.text_input("Nome do Produto", value=dados_p_atual[2] or "")

                            col_bp1, col_bp2 = st.columns(2)
                            with col_bp1: btn_salvar_prod = st.form_submit_button("💾 Salvar Alterações", type="primary")
                            with col_bp2: btn_excluir_prod = st.form_submit_button("🗑️ Excluir Produto", type="secondary")

                            if btn_salvar_prod:
                                with spinner_supernova("Atualizando produto..."):
                                    conn_up_p, db_tup = get_db_connection()
                                    try:
                                        cur_upp = conn_up_p.cursor()
                                        r_id_upp = int(id_p_ed) if db_tup == "postgres" else id_p_ed
                                        cur_upp.execute(
                                            "UPDATE produtos SET codigo_barras = %s, codigo_produto = %s, nome = %s WHERE id = %s" if db_tup == "postgres" else "UPDATE produtos SET codigo_barras = ?, codigo_produto = ?, nome = ? WHERE id = ?",
                                            (ep_cod_bar.strip(), ep_cod_prod.strip(), ep_nome.strip().upper(), r_id_upp)
                                        )
                                        conn_up_p.commit()
                                        carregar_produtos_cached.clear()
                                        _limpar_cache_bi()
                                        st.success("Produto atualizado com sucesso!")
                                        st.rerun()
                                    except Exception as e:
                                        conn_up_p.rollback()
                                        st.error(f"Erro ao atualizar produto: {e}")
                                    finally:
                                        conn_up_p.close()

                            if btn_excluir_prod:
                                with spinner_supernova("Excluindo produto..."):
                                    conn_del_p, db_tdp = get_db_connection()
                                    try:
                                        cur_delp = conn_del_p.cursor()
                                        r_id_delp = int(id_p_ed) if db_tdp == "postgres" else id_p_ed
                                        cur_delp.execute(
                                            "DELETE FROM produtos WHERE id = %s" if db_tdp == "postgres" else "DELETE FROM produtos WHERE id = ?",
                                            (r_id_delp,)
                                        )
                                        conn_del_p.commit()
                                        carregar_produtos_cached.clear()
                                        _limpar_cache_bi()
                                        st.success("Produto excluído com sucesso!")
                                        st.rerun()
                                    except Exception as e:
                                        conn_del_p.rollback()
                                        st.error(f"Erro ao excluir produto: {e}")
                                    finally:
                                        conn_del_p.close()
            else:
                st.info("Nenhum produto cadastrado.")

        with tab_forn:
            if "forn_form_suf" not in st.session_state:
                st.session_state["forn_form_suf"] = 0
            ff_suf = st.session_state["forn_form_suf"]
            with st.expander("➕ Cadastrar Novo Fornecedor", expanded=False):
                with st.form(f"cad_forn_form_{ff_suf}", clear_on_submit=False, enter_to_submit=False):
                    col_f1, col_f2, col_f3 = st.columns([2, 2, 3])
                    with col_f1: cod_forn_input = st.text_input("Código do Fornecedor", placeholder="", key=f"cf_cod_{ff_suf}")
                    with col_f2: cnpj_forn_input = st.text_input("CNPJ", placeholder="", key=f"cf_cnpj_{ff_suf}")
                    with col_f3: nome_forn_input = st.text_input("Nome do Fornecedor *", placeholder="", key=f"cf_nome_{ff_suf}")
                    if st.form_submit_button("➕ Cadastrar Fornecedor", type="primary"):
                        if not nome_forn_input.strip(): st.error("O Nome do Fornecedor é obrigatório.")
                        else:
                            with spinner_supernova("Cadastrando fornecedor..."):
                                conn, db_type = get_db_connection()
                                try:
                                    cursor = conn.cursor()
                                    cursor.execute("INSERT INTO fornecedores (codigo_fornecedor, cnpj, nome) VALUES (%s, %s, %s)" if db_type == "postgres" else "INSERT INTO fornecedores (codigo_fornecedor, cnpj, nome) VALUES (?, ?, ?)", (cod_forn_input.strip() if cod_forn_input else None, cnpj_forn_input.strip() if cnpj_forn_input else None, nome_forn_input.strip().upper()))
                                    conn.commit()
                                    carregar_fornecedores_cached.clear()
                                    st.session_state["forn_form_suf"] += 1
                                    st.success("Fornecedor cadastrado!")
                                    st.rerun()
                                except Exception as e:
                                    conn.rollback()
                                    st.error(f"Erro: {e}")
                                finally:
                                    conn.close()
            st.markdown("---")
            conn, db_type = get_db_connection()
            try:
                forns_cadastrados = pd.read_sql_query("SELECT id, codigo_fornecedor, cnpj, nome FROM fornecedores ORDER BY id DESC", conn)
            finally:
                conn.close()

            if not forns_cadastrados.empty:
                forns_cadastrados_show = forns_cadastrados.copy()
                forns_cadastrados_show["ID"] = range(1, len(forns_cadastrados_show) + 1)
                st.dataframe(forns_cadastrados_show[["ID", "codigo_fornecedor", "cnpj", "nome"]].rename(columns={"codigo_fornecedor": "Código do Fornecedor", "cnpj": "CNPJ", "nome": "Nome do Fornecedor"}), use_container_width=True, hide_index=True, height=250)

                st.markdown("### ✏️ Editar ou Excluir Fornecedor")
                opcoes_edit_forn = [(row["id"], f"{row['nome']} (Cód: {row['codigo_fornecedor'] or 'S/Cód'})") for _, row in forns_cadastrados.iterrows()]
                forn_sel_ed = st.selectbox("Selecione o fornecedor para editar ou excluir", options=opcoes_edit_forn, format_func=lambda x: x[1], key="sel_forn_editar")
                if forn_sel_ed:
                    id_f_ed = forn_sel_ed[0]
                    dados_f_atual = forns_cadastrados[forns_cadastrados["id"] == id_f_ed].iloc[0]

                    with st.form("form_edit_fornecedor", enter_to_submit=False):
                        ef_cod = st.text_input("Código do Fornecedor", value=str(dados_f_atual["codigo_fornecedor"] or ""))
                        ef_cnpj = st.text_input("CNPJ", value=str(dados_f_atual["cnpj"] or ""))
                        ef_nome = st.text_input("Nome do Fornecedor", value=str(dados_f_atual["nome"] or ""))
                        col_bf1, col_bf2 = st.columns(2)
                        with col_bf1: btn_salvar_forn = st.form_submit_button("💾 Salvar Alterações", type="primary")
                        with col_bf2: btn_excluir_forn = st.form_submit_button("🗑️ Excluir Fornecedor", type="secondary")

                        if btn_salvar_forn:
                            with spinner_supernova("Atualizando fornecedor..."):
                                conn_up_f, db_tuf = get_db_connection()
                                try:
                                    cur_upf = conn_up_f.cursor()
                                    r_id_upf = int(id_f_ed) if db_tuf == "postgres" else id_f_ed
                                    cur_upf.execute(
                                        "UPDATE fornecedores SET codigo_fornecedor = %s, cnpj = %s, nome = %s WHERE id = %s" if db_tuf == "postgres" else "UPDATE fornecedores SET codigo_fornecedor = ?, cnpj = ?, nome = ? WHERE id = ?",
                                        (ef_cod.strip(), ef_cnpj.strip(), ef_nome.strip().upper(), r_id_upf)
                                    )
                                    conn_up_f.commit()
                                    carregar_fornecedores_cached.clear()
                                    st.success("Fornecedor atualizado com sucesso!")
                                    st.rerun()
                                except Exception as e:
                                    conn_up_f.rollback()
                                    st.error(f"Erro ao atualizar fornecedor: {e}")
                                finally:
                                    conn_up_f.close()

                        if btn_excluir_forn:
                            with spinner_supernova("Excluindo fornecedor..."):
                                conn_del_f, db_tdf = get_db_connection()
                                try:
                                    cur_delf = conn_del_f.cursor()
                                    r_id_delf = int(id_f_ed) if db_tdf == "postgres" else id_f_ed
                                    cur_delf.execute(
                                        "DELETE FROM fornecedores WHERE id = %s" if db_tdf == "postgres" else "DELETE FROM fornecedores WHERE id = ?",
                                        (r_id_delf,)
                                    )
                                    conn_del_f.commit()
                                    carregar_fornecedores_cached.clear()
                                    st.success("Fornecedor excluído com sucesso!")
                                    st.rerun()
                                except Exception as e:
                                    conn_del_f.rollback()
                                    st.error(f"Erro ao excluir fornecedor: {e}")
                                finally:
                                    conn_del_f.close()
            else:
                st.info("Nenhum fornecedor cadastrado.")

    elif menu == "Gerenciar Usuários & Permissões" and is_admin:
        with spinner_supernova("Carregando usuários e permissões..."):
            st.title("👥 Gerenciar Usuários & Permissões")
        st.markdown("Defina os acessos ao sistema: **Conferente** (apenas digita o romaneio) ou **Gestor / Assistente** (acesso completo ao BI, bonificações, cadastros e usuários).")
        if "usr_form_suf" not in st.session_state:
            st.session_state["usr_form_suf"] = 0
        uf_suf = st.session_state["usr_form_suf"]
        with st.expander("➕ Cadastrar Novo Usuário", expanded=False):
            with st.form(f"cad_usr_form_{uf_suf}", clear_on_submit=False, enter_to_submit=False):
                u_col1, u_col2, u_col3, u_col4 = st.columns(4)
                with u_col1: nome_usr = st.text_input("Nome Completo *", placeholder="", key=f"cu_nome_{uf_suf}")
                with u_col2: login_usr = st.text_input("Login / Usuário *", placeholder="", key=f"cu_login_{uf_suf}")
                with u_col3: senha_usr = st.text_input("Senha *", type="password", placeholder="", key=f"cu_senha_{uf_suf}")
                with u_col4: perfil_usr = st.selectbox("Perfil de Acesso", ["Conferente", "Auxiliar", "Gestor"], index=0, key=f"cu_perfil_{uf_suf}")
                loja_usr = st.selectbox("Loja de Atuação do Usuário *", ["", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"], key=f"cu_loja_{uf_suf}")
                menus_usr = st.multiselect("Menus que este usuário poderá acessar", options=list(MENU_PERMISSOES_DISPONIVEIS.keys()), format_func=lambda x: MENU_PERMISSOES_DISPONIVEIS[x], default=list(MENU_PERMISSOES_DISPONIVEIS.keys()), key=f"cu_menus_{uf_suf}")
                if st.form_submit_button("✅ Criar Usuário", type="primary"):
                    if not nome_usr.strip() or not login_usr.strip() or not senha_usr.strip() or not menus_usr or (perfil_usr == "Conferente" and not loja_usr): st.error("Preencha os campos obrigatórios, selecione a loja do conferente e pelo menos um menu.")
                    else:
                        with spinner_supernova("Criando usuário..."):
                            conn, db_type = get_db_connection()
                            try:
                                cursor = conn.cursor()
                                senha_hash = gerar_hash_senha(senha_usr.strip())
                                cursor.execute("INSERT INTO usuarios (nome, login, senha, perfil, loja_atribuida, menus_permitidos) VALUES (%s, %s, %s, %s, %s, %s)" if db_type == "postgres" else "INSERT INTO usuarios (nome, login, senha, perfil, loja_atribuida, menus_permitidos) VALUES (?, ?, ?, ?, ?, ?)", (nome_usr.strip(), login_usr.strip(), senha_hash, perfil_usr, loja_usr.strip(), json.dumps(menus_usr, ensure_ascii=False)))
                                conn.commit()
                                st.session_state["usr_form_suf"] += 1
                                st.success(f"Usuário {nome_usr} criado!")
                                st.rerun()
                            except Exception as e:
                                conn.rollback()
                                st.error(f"Erro: {e}")
                            finally:
                                conn.close()
        st.markdown("---")
        conn, db_type = get_db_connection()
        try:
            df_users = pd.read_sql_query("SELECT id, nome, login, perfil, loja_atribuida, menus_permitidos FROM usuarios ORDER BY id ASC", conn)
        finally:
            conn.close()
        if not df_users.empty:
            df_users_show = df_users.copy()
            df_users_show["ID"] = range(1, len(df_users_show) + 1)
            st.dataframe(df_users_show[["ID", "nome", "login", "perfil", "loja_atribuida"]].rename(columns={"nome": "Nome", "login": "Login", "perfil": "Perfil", "loja_atribuida": "Loja de Atuação"}), use_container_width=True, hide_index=True, height=250)

            st.markdown("### ✏️ Editar ou Excluir Usuário")
            opcoes_edit_usr = [(row["id"], f"{row['nome']} (Login: {row['login']} | Perfil: {row['perfil']})") for _, row in df_users.iterrows()]
            usr_sel_ed = st.selectbox("Selecione o usuário para editar ou excluir", options=opcoes_edit_usr, format_func=lambda x: x[1], key="sel_usr_editar")
            if usr_sel_ed:
                id_u_ed = usr_sel_ed[0]
                dados_u_atual = df_users[df_users["id"] == id_u_ed].iloc[0]

                with st.form("form_edit_usuario", enter_to_submit=False):
                    eu_nome = st.text_input("Nome Completo", value=str(dados_u_atual["nome"]))
                    eu_login = st.text_input("Login / Usuário", value=str(dados_u_atual["login"]))
                    eu_senha = st.text_input("Nova Senha (Deixe em branco para manter a atual)", type="password")
                    perfis_disponiveis = ["Conferente", "Auxiliar", "Gestor"]
                    idx_perf = perfis_disponiveis.index(dados_u_atual["perfil"]) if dados_u_atual["perfil"] in perfis_disponiveis else 0
                    eu_perfil = st.selectbox("Perfil de Acesso", perfis_disponiveis, index=idx_perf)
                    lojas_edit_usr = ["", "LOJA 02 NOVA CIDADE", "LOJA 03 TERRA NOVA", "LOJA 04 MANOA", "LOJA 05 ZUMBI", "LOJA 06 OSWALDO FROTA", "LOJA 07 MOSAICO"]
                    loja_atual_usr = str(dados_u_atual.get("loja_atribuida", "") or "")
                    idx_loja_usr = lojas_edit_usr.index(loja_atual_usr) if loja_atual_usr in lojas_edit_usr else 0
                    eu_loja = st.selectbox("Loja de Atuação", lojas_edit_usr, index=idx_loja_usr)
                    try:
                        menus_usr_atual = json.loads(str(dados_u_atual.get("menus_permitidos", "") or "[]"))
                    except Exception:
                        menus_usr_atual = []
                    menus_usr_edit = st.multiselect("Menus que este usuário poderá acessar", options=list(MENU_PERMISSOES_DISPONIVEIS.keys()), format_func=lambda x: MENU_PERMISSOES_DISPONIVEIS[x], default=[x for x in menus_usr_atual if x in MENU_PERMISSOES_DISPONIVEIS], key=f"edit_menus_usr_{id_u_ed}")
                    col_bu1, col_bu2 = st.columns(2)
                    with col_bu1: btn_salvar_usr = st.form_submit_button("💾 Salvar Alterações", type="primary")
                    with col_bu2: btn_excluir_usr = st.form_submit_button("🗑️ Excluir Usuário", type="secondary")

                    if btn_salvar_usr:
                        with spinner_supernova("Atualizando usuário..."):
                            conn_up_u, db_tuu = get_db_connection()
                            try:
                                cur_upu = conn_up_u.cursor()
                                r_id_upu = int(id_u_ed) if db_tuu == "postgres" else id_u_ed
                                if eu_perfil == "Conferente" and not eu_loja:
                                    st.error("Selecione a loja de atuação do conferente.")
                                elif not menus_usr_edit:
                                    st.error("Selecione pelo menos um menu para o usuário.")
                                elif eu_senha.strip():
                                    hash_nova_s = gerar_hash_senha(eu_senha.strip())
                                    cur_upu.execute(
                                        "UPDATE usuarios SET nome = %s, login = %s, senha = %s, perfil = %s, loja_atribuida = %s, menus_permitidos = %s WHERE id = %s" if db_tuu == "postgres" else "UPDATE usuarios SET nome = ?, login = ?, senha = ?, perfil = ?, loja_atribuida = ?, menus_permitidos = ? WHERE id = ?",
                                        (eu_nome.strip(), eu_login.strip(), hash_nova_s, eu_perfil, eu_loja, json.dumps(menus_usr_edit, ensure_ascii=False), r_id_upu)
                                    )
                                else:
                                    cur_upu.execute(
                                        "UPDATE usuarios SET nome = %s, login = %s, perfil = %s, loja_atribuida = %s, menus_permitidos = %s WHERE id = %s" if db_tuu == "postgres" else "UPDATE usuarios SET nome = ?, login = ?, perfil = ?, loja_atribuida = ?, menus_permitidos = ? WHERE id = ?",
                                        (eu_nome.strip(), eu_login.strip(), eu_perfil, eu_loja, json.dumps(menus_usr_edit, ensure_ascii=False), r_id_upu)
                                    )
                                conn_up_u.commit()
                                st.success("Usuário atualizado com sucesso!")
                                st.rerun()
                            except Exception as e:
                                conn_up_u.rollback()
                                st.error(f"Erro ao atualizar usuário: {e}")
                            finally:
                                conn_up_u.close()

                    if btn_excluir_usr:
                        if str(dados_u_atual["login"]).lower() == "908":
                            st.error("Não é permitido excluir o usuário Administrador padrão (908).")
                        else:
                            with spinner_supernova("Excluindo usuário..."):
                                conn_del_u, db_tdu = get_db_connection()
                                try:
                                    cur_delu = conn_del_u.cursor()
                                    r_id_delu = int(id_u_ed) if db_tdu == "postgres" else id_u_ed
                                    cur_delu.execute(
                                        "DELETE FROM usuarios WHERE id = %s" if db_tdu == "postgres" else "DELETE FROM usuarios WHERE id = ?",
                                        (r_id_delu,)
                                    )
                                    conn_del_u.commit()
                                    st.success("Usuário excluído com sucesso!")
                                    st.rerun()
                                except Exception as e:
                                    conn_del_u.rollback()
                                    st.error(f"Erro ao excluir usuário: {e}")
                                finally:
                                    conn_del_u.close()
        else:
            st.info("Nenhum usuário cadastrado.")

    if is_admin:
        render_widget_flutuante_chatcontrol()

st.markdown("""
<div style="text-align: center; color: gray; font-size: 0.8em; margin-top: 30px; padding: 10px; border-top: 1px solid rgba(128,128,128,0.2);">
    HortiControl Supernova • Sistema de Recebimento de Hortifrúti
</div>
""", unsafe_allow_html=True)
