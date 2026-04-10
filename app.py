import streamlit as st
import os
import glob
import base64
import json
from pathlib import Path
from PIL import Image
import folium
from branca.element import MacroElement
from jinja2 import Template
from streamlit_folium import st_folium

# ---------- Config ----------
COMPANY_URL = "https://www.ariastechsolutions.com/"

# Paths relative to this file so they work locally and on Streamlit Cloud
_APP_DIR  = Path(__file__).parent
LOGO_PATH = _APP_DIR / "ats_logo.png"
DEFAULT_SIM_DATA = _APP_DIR / "sim_data"


# ---------- Helpers ----------
def encode_image_file(path: Path) -> str:
    with open(path, "rb") as fh:
        return "data:image/png;base64," + base64.b64encode(fh.read()).decode()


def load_folder(folder: Path):
    """Return (frames_b64_list, bounds) for a simulation folder, or None on error."""
    frame_files = sorted(
        glob.glob(str(folder / "frame_*.png")),
        key=lambda x: int(Path(x).stem.split("_")[1]),
    )
    pgw_file = folder / "world.pgw"
    if not frame_files or not pgw_file.exists():
        return None

    with Image.open(frame_files[0]) as img:
        width, height = img.size
    with open(pgw_file) as f:
        lines = f.readlines()
    px_size_x = float(lines[0].strip())
    px_size_y = float(lines[3].strip())
    left   = float(lines[4].strip())
    top    = float(lines[5].strip())
    right  = left + width  * px_size_x
    bottom = top  + height * px_size_y

    frames = [encode_image_file(Path(ff)) for ff in frame_files]
    return frames, [[bottom, left], [top, right]]


def detect_slick_groups(sim_data_dir: Path) -> dict:
    """
    Scan sim_data_dir for folders named slick_N_part_M and group them.
    Returns e.g. {"Slick 1": [Path(...part_1), Path(...part_2)], ...}
    """
    groups: dict = {}
    if not sim_data_dir.exists():
        return groups
    for folder in sorted(sim_data_dir.iterdir()):
        if not folder.is_dir():
            continue
        parts = folder.name.split("_")
        # Expect at least "slick", "<N>", "part", "<M>"
        if len(parts) >= 4 and parts[0] == "slick" and parts[2] == "part":
            slick_label = f"Slick {parts[1]}"
            groups.setdefault(slick_label, []).append(folder)
    return groups


# ---------- MacroElement ----------
class AnimationControl(MacroElement):
    def __init__(self, simulations, max_frames, initial_opacity, overlay_vars):
        super().__init__()
        self.max_frames      = max_frames
        self.initial_opacity = initial_opacity
        self._simulations_json  = json.dumps(simulations)
        self._overlay_vars_json = json.dumps(overlay_vars)

        self._template = Template("""
            {% macro header(this, kwargs) %}
            <style>
            #anim-panel {
              position:absolute; bottom:36px; left:50%; transform:translateX(-50%);
              z-index:9999;
              background:rgba(15,17,35,0.93);
              backdrop-filter:blur(8px);
              border:1px solid rgba(255,255,255,0.12);
              border-radius:14px;
              padding:10px 18px;
              display:flex; align-items:center; gap:16px;
              box-shadow:0 8px 32px rgba(0,0,0,0.5);
              color:#eee; font-family:system-ui,sans-serif; white-space:nowrap;
            }
            #anim-panel button {
              padding:6px 14px; border:none; border-radius:7px;
              font-size:14px; font-weight:700; cursor:pointer; transition:filter .15s;
            }
            #anim-panel button:hover { filter:brightness(1.25); }
            #playBtn  { background:#2ecc71; color:#111; }
            #pauseBtn { background:#f39c12; color:#111; }
            #stopBtn  { background:#e74c3c; color:#fff; }
            #anim-panel label { font-size:11px; color:#aaa; display:flex; flex-direction:column; align-items:center; gap:2px; }
            #anim-panel input[type=range] { accent-color:#2ecc71; cursor:pointer; width:120px; }
            .anim-val { color:#7fdbca; font-size:12px; }
            </style>
            {% endmacro %}

            {% macro html(this, kwargs) %}
            <div id="anim-panel">
              <button id="playBtn">&#9654; Play</button>
              <button id="pauseBtn">&#9646;&#9646;</button>
              <button id="stopBtn">&#9632;</button>
              <label>Frame: <span id="frameInfo" class="anim-val">1 / {{this.max_frames}}</span>
                <input type="range" id="frameSlider" min="0" max="{{this.max_frames - 1}}" value="0" step="1">
              </label>
              <label>Speed: <span id="speedVal" class="anim-val">200 ms</span>
                <input type="range" id="speedSlider" min="50" max="1000" value="200" step="50">
              </label>
              <label>Opacity: <span id="opacityVal" class="anim-val">{{this.initial_opacity | round(2)}}</span>
                <input type="range" id="opacitySlider" min="0" max="1" value="{{this.initial_opacity}}" step="0.05">
              </label>
            </div>
            {% endmacro %}

            {% macro script(this, kwargs) %}
            (function() {
              var simFrames   = {{ this._simulations_json | safe }};
              var overlayVars = {{ this._overlay_vars_json | safe }};
              var mapVar      = {{ this._parent.get_name() }};
              var maxFrames   = {{ this.max_frames }};
              var currentIdx  = 0;
              var intervalId  = null;
              var speed       = 200;
              var opacity     = {{ this.initial_opacity }};
              var initialized = false;

              function findLayers() {
                var layers = overlayVars.map(function(v) { return window[v]; }).filter(Boolean);
                if (layers.length > 0) return layers;
                var found = [];
                mapVar.eachLayer(function(l) {
                  if (l.setUrl && typeof l.setUrl === 'function' &&
                      l.getBounds && typeof l.getBounds === 'function') {
                    found.push(l);
                  }
                });
                return found;
              }

              function init() {
                if (initialized) return;
                var layers = findLayers();
                if (layers.length === 0) { console.log("[Anim] Waiting for layers..."); return; }
                initialized = true;
                console.log("[Anim] Initialized with", layers.length, "layers");

                function setFrame(idx) {
                  currentIdx = ((idx % maxFrames) + maxFrames) % maxFrames;
                  layers.forEach(function(l, si) {
                    if (si < simFrames.length && currentIdx < simFrames[si].length) {
                      l.setUrl(simFrames[si][currentIdx]);
                    }
                  });
                  document.getElementById("frameSlider").value = currentIdx;
                  document.getElementById("frameInfo").textContent = (currentIdx + 1) + " / " + maxFrames;
                }

                function setOpacity(val) {
                  opacity = val;
                  document.getElementById("opacityVal").textContent = opacity.toFixed(2);
                  layers.forEach(function(l) { if (l.setOpacity) l.setOpacity(opacity); });
                }

                document.getElementById("playBtn").onclick = function() {
                  if (intervalId) return;
                  intervalId = setInterval(function() { setFrame(currentIdx + 1); }, speed);
                };
                document.getElementById("pauseBtn").onclick = function() {
                  clearInterval(intervalId); intervalId = null;
                };
                document.getElementById("stopBtn").onclick = function() {
                  clearInterval(intervalId); intervalId = null; setFrame(0);
                };
                document.getElementById("frameSlider").oninput = function() {
                  clearInterval(intervalId); intervalId = null;
                  setFrame(parseInt(this.value));
                };
                document.getElementById("speedSlider").oninput = function() {
                  speed = parseInt(this.value);
                  document.getElementById("speedVal").textContent = speed + " ms";
                  if (intervalId) {
                    clearInterval(intervalId);
                    intervalId = setInterval(function() { setFrame(currentIdx + 1); }, speed);
                  }
                };
                document.getElementById("opacitySlider").oninput = function() {
                  setOpacity(parseFloat(this.value));
                };
              }

              mapVar.whenReady(function() { setTimeout(init, 500); });
              window.addEventListener('load', init);
              setTimeout(init, 1500);
            })();
            {% endmacro %}
        """)


# ---------- Page setup ----------
st.set_page_config(page_title="Oil Spill Trajectory Visualizer", layout="wide")

# ---------- Sidebar ----------
with st.sidebar:
    # Logo
    if LOGO_PATH.exists():
        logo_b64 = base64.b64encode(LOGO_PATH.read_bytes()).decode()
        st.markdown(
            f'<a href="{COMPANY_URL}" target="_blank">'
            f'<img src="data:image/png;base64,{logo_b64}" style="width:100%;margin-bottom:16px;"></a>',
            unsafe_allow_html=True,
        )

    st.markdown("---")

    # Dynamic sim_data path
    sim_data_input = st.text_input(
        "Simulation data folder",
        value=str(DEFAULT_SIM_DATA),
        help="Path to the folder containing slick_N_part_M subfolders.",
    )
    sim_data_dir = Path(sim_data_input.strip())

    st.markdown("---")
    st.header("Simulations")

    slick_groups = detect_slick_groups(sim_data_dir)

    if not slick_groups:
        st.warning("No slick folders found in the specified directory.")
        st.stop()

    show_slick = {name: st.checkbox(name, value=True) for name in slick_groups}

    st.markdown("---")
    initial_opacity = st.slider("Initial Opacity", 0.0, 1.0, 0.7, 0.05)


# ---------- Pre-load all simulations ----------
@st.cache_data(show_spinner="Loading simulation frames...")
def load_all_simulations(sim_data_str: str, group_names: tuple, group_folders: tuple):
    """Cache keyed on the folder path + discovered group structure."""
    result = {}
    for slick_name, folders in zip(group_names, group_folders):
        parts = []
        for folder_path in folders:
            data = load_folder(Path(folder_path))
            if data:
                frames, bounds = data
                parts.append({"name": Path(folder_path).name, "frames": frames, "bounds": bounds})
        result[slick_name] = parts
    return result

# Build hashable args for cache key
_group_names  = tuple(slick_groups.keys())
_group_folders = tuple(tuple(str(p) for p in paths) for paths in slick_groups.values())

all_slicks = load_all_simulations(str(sim_data_dir), _group_names, _group_folders)

# ---------- Filter by checkbox ----------
active_parts = []
for slick_name, checked in show_slick.items():
    if checked:
        parts = all_slicks.get(slick_name, [])
        active_parts.extend(parts)
        if parts:
            frame_count = max(len(p["frames"]) for p in parts)
            st.sidebar.success(f"✅ {slick_name} — {len(parts)} parts · {frame_count} frames")

if not active_parts:
    st.info("Select at least one slick in the sidebar.")
    st.stop()

max_frames = max(len(p["frames"]) for p in active_parts)

# ---------- Title ----------
st.title("Oil Spill Trajectory Visualizer")

# ---------- Build Folium map ----------
all_lats = [r[0] for p in active_parts for r in p["bounds"]]
all_lons = [r[1] for p in active_parts for r in p["bounds"]]
center = [(min(all_lats) + max(all_lats)) / 2, (min(all_lons) + max(all_lons)) / 2]
sw = [min(all_lats), min(all_lons)]
ne = [max(all_lats), max(all_lons)]

m = folium.Map(location=center, zoom_start=10, tiles="OpenStreetMap")
m.fit_bounds([sw, ne])

overlay_js_vars = []
for part in active_parts:
    ov = folium.raster_layers.ImageOverlay(
        image=part["frames"][0],
        bounds=part["bounds"],
        opacity=initial_opacity,
        name=part["name"],
        interactive=False,
    )
    ov.add_to(m)
    overlay_js_vars.append(ov.get_name())

folium.LayerControl().add_to(m)

anim_control = AnimationControl(
    simulations=[p["frames"] for p in active_parts],
    max_frames=max_frames,
    initial_opacity=initial_opacity,
    overlay_vars=overlay_js_vars,
)
m.add_child(anim_control)

# ---------- Render ----------
st_folium(m, width="100%", height=680, returned_objects=[])
