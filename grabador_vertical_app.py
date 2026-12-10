"""
Grabador de pantalla VERTICAL que sigue al mouse - con interfaz

Instalación (una sola vez):
    python -m pip install mss opencv-python numpy pynput

Uso:
    python grabador_vertical_app.py

Flujo:
    1. Configura la escala (zoom), formato, cámara, etc.
    2. Pulsa "INICIAR GRABACIÓN" (hay cuenta regresiva para que te acomodes).
    3. Mientras grabas:
         Alt + rueda  -> zoom en vivo (la rueda sola sigue haciendo scroll normal)
         F6 / F7      -> acercar / alejar
         F5           -> fijar / soltar la cámara (se queda quieta)
         F8           -> volver al zoom inicial
         F9           -> detener (o botón "Detener" del panelito)

         Modo de cámara "Quieta": el recuadro NO se mueve mientras el mouse
         está dentro; solo se mueve para seguirlo cuando el mouse se acerca
         al borde o sale del recuadro.
"""
import ctypes
import os
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import cv2
import mss
import numpy as np
from pynput import keyboard, mouse

# Que Windows use los píxeles reales (evita desfases con escala 125%/150%)
try:
    ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass

GROSOR_MARCO = 4
COLOR_MARCO = "#ff2020"
WM_MOUSEWHEEL = 0x020A
ZOOM_MAX = 6.0

FORMATOS = {
    "Vertical 9:16 · 1080x1920 (TikTok / Reels)": (1080, 1920),
    "Vertical 9:16 ligero · 720x1280": (720, 1280),
    "Vertical 4:5 · 1080x1350 (Instagram)": (1080, 1350),
    "Cuadrado 1:1 · 1080x1080": (1080, 1080),
}

RUEDAS = {
    "Alt + rueda (recomendado)": "alt",
    "Ctrl + rueda": "ctrl",
    "Shift + rueda": "shift",
    "Solo la rueda (bloquea el scroll)": "siempre",
    "No usar la rueda (solo teclas F6 / F7)": "nunca",
}
VK = {"alt": 0x12, "ctrl": 0x11, "shift": 0x10}

CAMARA = {
    "Quieta: solo se mueve cuando el mouse sale o llega al borde del recuadro": "quedada",
    "Siempre sigue al mouse": "siempre",
}


def excluir_de_captura(w, click_a_traves=False):
    """Hace que una ventana NO aparezca en las capturas de pantalla (Windows 10 2004+)."""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(w.winfo_id()) or w.winfo_id()
        estilo = user32.GetWindowLongW(hwnd, -20)
        estilo |= 0x80  # TOOLWINDOW
        if click_a_traves:
            estilo |= 0x80000 | 0x20  # LAYERED | TRANSPARENT
        user32.SetWindowLongW(hwnd, -20, estilo)
        user32.SetWindowDisplayAffinity(hwnd, 0x11)
    except Exception:
        pass


class MarcoEnPantalla:
    """Marco rojo alrededor del área grabada. Está fuera del área capturada y
    excluido de la captura: nunca sale en el video."""

    def __init__(self, root):
        self.barras = []
        for _ in range(4):
            w = tk.Toplevel(root)
            w.overrideredirect(True)
            w.attributes("-topmost", True)
            w.configure(bg=COLOR_MARCO)
            w.geometry("1x1+0+0")
            w.update_idletasks()
            excluir_de_captura(w, click_a_traves=True)
            self.barras.append(w)

    def mover(self, left, top, ancho, alto):
        t = GROSOR_MARCO
        arriba, abajo, izq, der = self.barras
        arriba.geometry(f"{ancho + 2 * t}x{t}{left - t:+d}{top - t:+d}")
        abajo.geometry(f"{ancho + 2 * t}x{t}{left - t:+d}{top + alto:+d}")
        izq.geometry(f"{t}x{alto}{left - t:+d}{top:+d}")
        der.geometry(f"{t}x{alto}{left + ancho:+d}{top:+d}")

    def cerrar(self):
        for b in self.barras:
            try:
                b.destroy()
            except Exception:
                pass


class App:
    VISTA_W, VISTA_H = 256, 144

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Grabador vertical que sigue al mouse")
        self.root.resizable(False, False)

        with mss.MSS() as sct:
            self.monitores = [(m["left"], m["top"], m["width"], m["height"])
                              for m in sct.monitors[1:]]
        nombres_mon = [f"Monitor {i + 1} ({w}x{h})"
                       for i, (_, _, w, h) in enumerate(self.monitores)]

        # Variables de configuración
        self.v_monitor = tk.StringVar(value=nombres_mon[0])
        self.v_formato = tk.StringVar(value=list(FORMATOS)[0])
        self.v_zoom = tk.DoubleVar(value=1.5)
        self.v_camara = tk.IntVar(value=3)
        self.v_fps = tk.StringVar(value="30")
        self.v_rueda = tk.StringVar(value=list(RUEDAS)[0])
        self.v_modo_cam = tk.StringVar(value=list(CAMARA)[0])
        self.v_marco = tk.BooleanVar(value=True)
        self.v_cursor = tk.BooleanVar(value=True)
        self.v_espera = tk.IntVar(value=3)
        carpeta = os.path.join(os.path.expanduser("~"), "Videos")
        self.v_carpeta = tk.StringVar(
            value=carpeta if os.path.isdir(carpeta) else os.path.expanduser("~"))

        self.estado = {"detener": False}
        self.grabando = False
        self.ms_listener = None
        self.kb_listener = None
        self.marco = None
        self.panel = None
        self.out = None
        self.sct = None

        self._construir(nombres_mon)
        self.actualizar_vista()

    # ------------------------------------------------------------------ GUI
    def _construir(self, nombres_mon):
        pad = {"padx": 10, "pady": 4}
        f = ttk.Frame(self.root, padding=10)
        f.grid()

        ttk.Label(f, text="Grabador vertical que sigue al mouse",
                  font=("Segoe UI", 14, "bold")).grid(row=0, column=0, columnspan=2,
                                                      sticky="w", pady=(0, 6))

        # --- Pantalla y formato
        b1 = ttk.LabelFrame(f, text="1. Qué grabar")
        b1.grid(row=1, column=0, sticky="nsew", padx=(0, 8), pady=4)
        ttk.Label(b1, text="Monitor:").grid(row=0, column=0, sticky="w", **pad)
        c_mon = ttk.Combobox(b1, textvariable=self.v_monitor, values=nombres_mon,
                             state="readonly", width=30)
        c_mon.grid(row=0, column=1, **pad)
        ttk.Label(b1, text="Formato del video:").grid(row=1, column=0, sticky="w", **pad)
        c_for = ttk.Combobox(b1, textvariable=self.v_formato, values=list(FORMATOS),
                             state="readonly", width=30)
        c_for.grid(row=1, column=1, **pad)
        ttk.Label(b1, text="Cuadros por segundo:").grid(row=2, column=0, sticky="w", **pad)
        ttk.Combobox(b1, textvariable=self.v_fps, values=["24", "30", "60"],
                     state="readonly", width=6).grid(row=2, column=1, sticky="w", **pad)
        c_mon.bind("<<ComboboxSelected>>", lambda e: self.actualizar_vista())
        c_for.bind("<<ComboboxSelected>>", lambda e: self.actualizar_vista())

        # --- Escala
        b2 = ttk.LabelFrame(f, text="2. Escala (zoom inicial)")
        b2.grid(row=1, column=1, sticky="nsew", pady=4)
        self.escala = tk.Scale(b2, from_=0.3, to=ZOOM_MAX, resolution=0.05,
                               orient="horizontal", length=260, variable=self.v_zoom,
                               command=lambda e: self.actualizar_vista())
        self.escala.grid(row=0, column=0, padx=10, pady=(6, 0))
        ttk.Label(b2, text="← ver más pantalla          acercar más →",
                  foreground="#666").grid(row=1, column=0)
        self.vista = tk.Canvas(b2, width=self.VISTA_W, height=self.VISTA_H,
                               bg="#1e1e1e", highlightthickness=0)
        self.vista.grid(row=2, column=0, padx=10, pady=(6, 2))
        self.lbl_vista = ttk.Label(b2, text="")
        self.lbl_vista.grid(row=3, column=0, pady=(0, 6))

        # --- Cámara y rueda
        b3 = ttk.LabelFrame(f, text="3. Cámara y zoom en vivo")
        b3.grid(row=2, column=0, columnspan=2, sticky="ew", pady=4)
        ttk.Label(b3, text="Velocidad de la cámara:").grid(row=0, column=0, sticky="w", **pad)
        tk.Scale(b3, from_=1, to=10, orient="horizontal", length=200,
                 variable=self.v_camara).grid(row=0, column=1, sticky="w", **pad)
        ttk.Label(b3, text="(1 = muy suave y lenta · 10 = pegada al mouse; "
                           "en modo quieto es la velocidad con la que se mueve)",
                  foreground="#666").grid(row=0, column=2, sticky="w")
        ttk.Label(b3, text="Zoom en vivo con:").grid(row=1, column=0, sticky="w", **pad)
        ttk.Combobox(b3, textvariable=self.v_rueda, values=list(RUEDAS),
                     state="readonly", width=36).grid(row=1, column=1, columnspan=2,
                                                      sticky="w", **pad)
        ttk.Label(b3, text="Movimiento de la cámara:").grid(row=2, column=0, sticky="w", **pad)
        ttk.Combobox(b3, textvariable=self.v_modo_cam, values=list(CAMARA),
                     state="readonly", width=54).grid(row=2, column=1, columnspan=2,
                                                       sticky="w", **pad)
        ttk.Label(b3, text="Así la rueda sola sigue sirviendo para bajar la conversación. "
                           "También: F6 acercar · F7 alejar · F8 zoom inicial · F5 fijar/soltar cámara.",
                  foreground="#666", wraplength=560).grid(row=3, column=0, columnspan=3,
                                                          sticky="w", padx=10, pady=(0, 6))

        # --- Opciones
        b4 = ttk.LabelFrame(f, text="4. Opciones y destino")
        b4.grid(row=3, column=0, columnspan=2, sticky="ew", pady=4)
        ttk.Checkbutton(b4, text="Mostrar marco rojo en pantalla (no sale en el video)",
                        variable=self.v_marco).grid(row=0, column=0, columnspan=3,
                                                    sticky="w", **pad)
        ttk.Checkbutton(b4, text="Puntero amarillo en el video",
                        variable=self.v_cursor).grid(row=1, column=0, columnspan=3,
                                                     sticky="w", **pad)
        ttk.Label(b4, text="Cuenta regresiva (segundos):").grid(row=2, column=0, sticky="w", **pad)
        tk.Spinbox(b4, from_=0, to=10, width=4, textvariable=self.v_espera).grid(
            row=2, column=1, sticky="w", **pad)
        ttk.Label(b4, text="Guardar en la carpeta:").grid(row=3, column=0, sticky="w", **pad)
        ttk.Entry(b4, textvariable=self.v_carpeta, width=44).grid(row=3, column=1, **pad)
        ttk.Button(b4, text="Cambiar...", command=self.elegir_carpeta).grid(row=3, column=2, **pad)

        # --- Botón iniciar
        self.btn = tk.Button(f, text="●  INICIAR GRABACIÓN", font=("Segoe UI", 13, "bold"),
                             bg="#d62828", fg="white", activebackground="#a61e1e",
                             activeforeground="white", relief="flat", height=2,
                             command=self.iniciar)
        self.btn.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 2))

    def elegir_carpeta(self):
        c = filedialog.askdirectory(initialdir=self.v_carpeta.get())
        if c:
            self.v_carpeta.set(c)

    def monitor_actual(self):
        nombre = self.v_monitor.get()
        idx = int(nombre.split()[1]) - 1
        return self.monitores[idx]

    def formato_actual(self):
        return FORMATOS[self.v_formato.get()]

    def zoom_minimo(self):
        _, _, mw, mh = self.monitor_actual()
        ow, oh = self.formato_actual()
        return mh * (ow / oh) / mw

    def actualizar_vista(self):
        _, _, mw, mh = self.monitor_actual()
        ow, oh = self.formato_actual()
        ratio = ow / oh
        zmin = max(0.05, int(self.zoom_minimo() * 20 + 0.999) / 20)
        self.escala.configure(from_=zmin)
        if self.v_zoom.get() < zmin:
            self.v_zoom.set(zmin)
        z = self.v_zoom.get()

        crop_h = mh / z
        crop_w = crop_h * ratio

        s = min(self.VISTA_W / mw, self.VISTA_H / mh)
        pw, ph = mw * s, mh * s
        ox, oy = (self.VISTA_W - pw) / 2, (self.VISTA_H - ph) / 2
        c = self.vista
        c.delete("all")
        c.create_rectangle(ox, oy, ox + pw, oy + ph, fill="#3a3a3a", outline="#777")
        cw, ch = min(crop_w, mw) * s, min(crop_h, mh) * s
        cx, cy = ox + (pw - cw) / 2, oy + (ph - ch) / 2
        c.create_rectangle(cx, cy, cx + cw, cy + ch, fill="#555", outline="#ffd400", width=2)
        pct = min(1.0, crop_w / mw) * 100
        extra = "  (con barras negras)" if crop_h > mh else ""
        self.lbl_vista.configure(
            text=f"Zoom {z:.2f}x · verás ~{pct:.0f}% del ancho de la pantalla{extra}")

    # ------------------------------------------------------------ Grabación
    def iniciar(self):
        mx, my, mw, mh = self.monitor_actual()
        self.mon = (mx, my, mw, mh)
        self.ow, self.oh = self.formato_actual()
        self.relacion = self.ow / self.oh
        self.zoom_min = self.zoom_minimo()
        self.zoom_ini = max(self.zoom_min, min(ZOOM_MAX, self.v_zoom.get()))
        self.suav = 0.02 + (self.v_camara.get() - 1) * 0.05
        self.fps = int(self.v_fps.get())
        self.modo_rueda = RUEDAS[self.v_rueda.get()]
        self.modo_cam = CAMARA[self.v_modo_cam.get()]
        self.dibujar_cursor = self.v_cursor.get()
        self.ruta = os.path.join(self.v_carpeta.get(),
                                 time.strftime("grabacion_%Y%m%d_%H%M%S.mp4"))
        if not os.path.isdir(self.v_carpeta.get()):
            messagebox.showerror("Carpeta", "La carpeta de destino no existe.")
            return

        self.z_obj = self.zoom_ini
        self.estado["detener"] = False
        self.grabando = True
        self.congelado = False
        self.root.withdraw()

        self._crear_panel()
        self._iniciar_listeners()
        espera = max(0, self.v_espera.get())
        self.cuenta(espera)

    def _crear_panel(self):
        mx, my, mw, mh = self.mon
        p = tk.Toplevel(self.root)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        p.configure(bg="#222")
        self.lbl_panel = tk.Label(p, text="", fg="white", bg="#222",
                                  font=("Segoe UI", 10, "bold"), padx=8)
        self.lbl_panel.pack(side="left")
        tk.Button(p, text="■ Detener", bg="#d62828", fg="white", relief="flat",
                  command=lambda: self.estado.__setitem__("detener", True)
                  ).pack(side="left", padx=4, pady=4)
        self.btn_fijar = tk.Button(p, text="Fijar (F5)", bg="#2d6cdf", fg="white",
                                   relief="flat", command=self._toggle_congelado)
        self.btn_fijar.pack(side="left", padx=4, pady=4)
        p.geometry(f"+{mx + 12}+{my + mh - 130}")
        p.update_idletasks()
        excluir_de_captura(p)
        self.lbl_panel.bind("<ButtonPress-1>", self._arrastre_ini)
        self.lbl_panel.bind("<B1-Motion>", self._arrastre)
        self.panel = p
        self._texto_panel = ""

    def _arrastre_ini(self, e):
        self._dx = e.x_root - self.panel.winfo_x()
        self._dy = e.y_root - self.panel.winfo_y()

    def _arrastre(self, e):
        self.panel.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _toggle_congelado(self):
        """Congela o suelta la cámara: fijada, deja de seguir al mouse y se queda
        quieta (la grabación continúa); suelta, vuelve a seguir al mouse."""
        self.congelado = not self.congelado
        if getattr(self, "btn_fijar", None):
            self.btn_fijar.configure(
                text="Soltar (F5)" if self.congelado else "Fijar (F5)",
                bg="#8a8a8a" if self.congelado else "#2d6cdf")

    def _iniciar_listeners(self):
        def al_presionar(key):
            if key == keyboard.Key.f9:
                self.estado["detener"] = True
                return False
            if key == keyboard.Key.f5:
                self._toggle_congelado()
            elif key == keyboard.Key.f6:
                self.z_obj = min(ZOOM_MAX, self.z_obj * 1.25)
            elif key == keyboard.Key.f7:
                self.z_obj = max(self.zoom_min, self.z_obj / 1.25)
            elif key == keyboard.Key.f8:
                self.z_obj = self.zoom_ini

        self.kb_listener = keyboard.Listener(on_press=al_presionar)
        self.kb_listener.start()

        if self.modo_rueda != "nunca":
            self.ms_listener = mouse.Listener(win32_event_filter=self._filtro_rueda)
            self.ms_listener.start()

    def _filtro_rueda(self, msg, data):
        if msg != WM_MOUSEWHEEL:
            return
        if self.modo_rueda in VK:
            if not (ctypes.windll.user32.GetAsyncKeyState(VK[self.modo_rueda]) & 0x8000):
                return  # sin la tecla: la rueda hace scroll normal
        try:
            delta = ctypes.c_short((data.mouseData >> 16) & 0xFFFF).value
            nuevo = self.z_obj * (1.12 ** (delta / 120.0))
            self.z_obj = max(self.zoom_min, min(ZOOM_MAX, nuevo))
        except Exception:
            pass
        self.ms_listener.suppress_event()  # que no haga scroll mientras haces zoom

    def cuenta(self, n):
        if self.estado["detener"]:
            return self.finalizar(cancelado=True)
        if n > 0:
            self.lbl_panel.configure(text=f"Grabando en {n}...")
            self.root.after(1000, self.cuenta, n - 1)
        else:
            self.comenzar()

    def comenzar(self):
        try:
            self.sct = mss.MSS()
            self.out = cv2.VideoWriter(self.ruta, cv2.VideoWriter_fourcc(*"mp4v"),
                                       self.fps, (self.ow, self.oh))
            if self.v_marco.get():
                self.marco = MarcoEnPantalla(self.root)
            self.mouse_ctrl = mouse.Controller()
            mx, my = self.mouse_ctrl.position
            self.cam_x, self.cam_y = float(mx), float(my)
            self.z = self.zoom_ini
            self.t0 = time.perf_counter()
            self.frames = 0
            self.tick()
        except Exception as e:
            self.finalizar(error=str(e))

    def tick(self):
        if self.estado["detener"]:
            return self.finalizar()
        try:
            self._procesar_frame()
        except Exception as e:
            return self.finalizar(error=str(e))
        espera = (self.t0 + self.frames / self.fps) - time.perf_counter()
        self.root.after(max(1, int(espera * 1000)), self.tick)

    def _procesar_frame(self):
        mon_x, mon_y, mon_w, mon_h = self.mon
        mx, my = self.mouse_ctrl.position

        self.z += (self.z_obj - self.z) * 0.2

        crop_h = max(2, int(mon_h / self.z))
        crop_w = max(2, int(crop_h * self.relacion))

        if not self.congelado:
            if self.modo_cam == "siempre":
                self.cam_x += (mx - self.cam_x) * self.suav
                self.cam_y += (my - self.cam_y) * self.suav
            else:
                # Modo quieto: mientras el cursor está dentro de la "zona libre"
                # (el recorte con un margen del 10% por los lados) el recuadro
                # se queda quieto; solo lo sigue cuando el cursor se acerca
                # al borde o lo sale.
                m = max(4, int(0.10 * crop_w))
                dentro_x = self.cam_x - crop_w / 2 + m <= mx <= self.cam_x + crop_w / 2 - m
                dentro_y = self.cam_y - crop_h / 2 + m <= my <= self.cam_y + crop_h / 2 - m
                if not (dentro_x and dentro_y):
                    self.cam_x += (mx - self.cam_x) * self.suav
                    self.cam_y += (my - self.cam_y) * self.suav

        left = int(self.cam_x - crop_w / 2)
        top = int(self.cam_y - crop_h / 2)

        if crop_w <= mon_w:
            left = max(mon_x, min(left, mon_x + mon_w - crop_w))
        else:
            left = mon_x - (crop_w - mon_w) // 2
        if crop_h <= mon_h:
            top = max(mon_y, min(top, mon_y + mon_h - crop_h))
        else:
            top = mon_y - (crop_h - mon_h) // 2

        ix0, iy0 = max(left, mon_x), max(top, mon_y)
        ix1 = min(left + crop_w, mon_x + mon_w)
        iy1 = min(top + crop_h, mon_y + mon_h)
        iw, ih = ix1 - ix0, iy1 - iy0

        if self.marco:
            self.marco.mover(ix0, iy0, iw, ih)

        captura = np.ascontiguousarray(np.array(self.sct.grab(
            {"left": ix0, "top": iy0, "width": iw, "height": ih}))[:, :, :3])
        if iw == crop_w and ih == crop_h:
            frame = captura
        else:
            frame = np.zeros((crop_h, crop_w, 3), dtype=np.uint8)
            frame[iy0 - top:iy0 - top + ih, ix0 - left:ix0 - left + iw] = captura

        if self.dibujar_cursor:
            cx, cy = int(mx - left), int(my - top)
            if 0 <= cx < crop_w and 0 <= cy < crop_h:
                esc = crop_h / self.oh
                r = max(3, int(14 * esc))
                g = max(1, int(2 * esc))
                cv2.circle(frame, (cx, cy), r, (0, 0, 0), g + max(1, int(2 * esc)))
                cv2.circle(frame, (cx, cy), r, (0, 255, 255), g)
                cv2.circle(frame, (cx, cy), max(2, int(5 * esc)), (0, 255, 255), -1)

        frame = cv2.resize(frame, (self.ow, self.oh), interpolation=cv2.INTER_AREA)

        transcurrido = time.perf_counter() - self.t0
        debidos = int(transcurrido * self.fps) + 1
        while self.frames < debidos:
            self.out.write(frame)
            self.frames += 1

        seg = int(transcurrido)
        fijado = "  [FIJADO]" if self.congelado else ""
        texto = f"● REC {seg // 60:02d}:{seg % 60:02d}   Zoom {self.z_obj:.1f}x{fijado}   (F5 fija · F9 detiene)"
        if texto != self._texto_panel:
            self.lbl_panel.configure(text=texto)
            self._texto_panel = texto

    def finalizar(self, cancelado=False, error=None):
        self.grabando = False
        for l in (self.ms_listener, self.kb_listener):
            try:
                if l:
                    l.stop()
            except Exception:
                pass
        self.ms_listener = self.kb_listener = None
        if self.out:
            self.out.release()
        if self.sct:
            self.sct.close()
        if self.marco:
            self.marco.cerrar()
        if self.panel:
            self.panel.destroy()
        guardado = self.out is not None
        self.out = self.sct = self.marco = self.panel = None

        self.root.deiconify()
        if error:
            messagebox.showerror("Error al grabar", error)
        elif guardado and not cancelado:
            if messagebox.askyesno("Listo",
                                   f"Video guardado en:\n{self.ruta}\n\n¿Abrir la carpeta?"):
                try:
                    os.startfile(os.path.dirname(self.ruta))
                except Exception:
                    pass

    def correr(self):
        self.root.mainloop()


if __name__ == "__main__":
    App().correr()
