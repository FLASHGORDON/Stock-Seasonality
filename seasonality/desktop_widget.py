"""Native desktop widget: the /widget page in a borderless panel on the desktop, drawn by the menu-bar app itself.

Why not Übersicht: it is a background app showing the page in an iframe, and macOS sends clicks to a background app
only once it has been activated, so the first click on a button was lost. This panel is a non-activating NSPanel whose
web view accepts the first mouse click: buttons work the moment the pointer is over them, even while another app is
active, and that app stays active. Clicking into a search box makes the panel take the keyboard (Spotlight-style)
without activating this app. The blur behind it is kept on when the panel isn't focused, so it never changes look.

Main thread only (AppKit). desktop.py creates one DesktopWidget once the dashboard server is up.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import logging
from pathlib import Path
from urllib.parse import urlsplit

import objc
import WebKit  # noqa: F401  (loads the WK* protocols used below)
from AppKit import (NSAppearance, NSBezierPath, NSColor, NSCursor, NSEvent, NSMakeRect, NSPanel, NSScreen,
                    NSTrackingArea, NSView, NSVisualEffectView, NSWorkspace)
from Foundation import NSURL, NSObject, NSURLRequest
from WebKit import WKUserContentController, WKWebView, WKWebViewConfiguration

log = logging.getLogger(__name__)

W, H, MARGIN, TOP = 340, 680, 22, 36      # default size and top-right placement, as in the Übersicht widget
MIN_W, MIN_H = 280, 320
HANDLE, OPEN_W, GRIP, RADIUS = 34, 160, 16, 14   # OPEN_W: header space left clickable for Ideas and Open
BRIDGE = "stockSeasonality"               # window.webkit.messageHandlers.stockSeasonality in widget.html

# AppKit constants (numeric, so this module needs only the Cocoa and WebKit bindings)
STYLE = 0 | (1 << 7)                      # borderless | non-activating panel
SPACES = (1 << 0) | (1 << 4) | (1 << 6)   # every Space | stays put in Mission Control | not in Cmd-` cycling
TRACK = 0x01 | 0x02 | 0x80 | 0x200        # entered/exited | moved | even when this app isn't active | visible rect
FLOATING_LEVEL = 3
SIZABLE, MIN_X, MAX_Y, MIN_Y = 2 | 16, 1, 32, 8   # autoresizing: width+height | left margin | top margin | bottom margin


def _desktop_level() -> int:
    """Just above Finder's desktop icons (which cover the screen and would otherwise take the clicks), below windows."""
    try:
        cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
        cg.CGWindowLevelForKey.restype, cg.CGWindowLevelForKey.argtypes = ctypes.c_int32, [ctypes.c_int32]
        return cg.CGWindowLevelForKey(18) + 1   # kCGDesktopIconWindowLevelKey
    except (OSError, AttributeError):
        return -2147483603 + 1


_current: DesktopWidget | None = None     # the one widget; the Objective-C views and delegates call back into it


def _open_external(url: str) -> None:
    if urlsplit(url).scheme in ("http", "https"):
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))


# ---------------------------------------------------------------- Objective-C classes
class _Panel(NSPanel):
    def canBecomeKeyWindow(self):   # borderless windows refuse by default; the search boxes need the keyboard
        return True

    def canBecomeMainWindow(self):
        return False


class _WebView(WKWebView):
    def acceptsFirstMouse_(self, event):  # the click that lands on an inactive panel is a real click, not just focus
        return True


class _Content(NSView):
    """Rounded host of the blur, the page and the handles. Its tracking area reports the pointer even while this app
    is in the background, and passes the moves to the page so hover highlights show without taking focus."""

    def acceptsFirstMouse_(self, event):
        return True

    def updateTrackingAreas(self):
        for area in list(self.trackingAreas()):
            self.removeTrackingArea_(area)
        self.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(self.bounds(), TRACK, self, None))
        objc.super(_Content, self).updateTrackingAreas()

    @objc.python_method
    def _forward(self, name, event):
        if _current and _current.web is not None and not self.window().isKeyWindow():
            getattr(_current.web, name)(event)

    def mouseMoved_(self, event):
        self._forward("mouseMoved_", event)

    def mouseEntered_(self, event):
        self._forward("mouseMoved_", event)

    def mouseExited_(self, event):
        self._forward("mouseExited_", event)


class _DragStrip(NSView):
    """Transparent strip over the page header: drag to move the widget, double-click to put it back at the top right."""

    def acceptsFirstMouse_(self, event):
        return True

    def resetCursorRects(self):
        self.addCursorRect_cursor_(self.bounds(), NSCursor.openHandCursor())

    def mouseDown_(self, event):
        if event.clickCount() == 2:
            if _current:
                _current.reset_frame()
            return
        self.window().performWindowDragWithEvent_(event)


class _Grip(NSView):
    """Bottom-right corner: drag to resize (the top-left corner stays put), double-click for the default size."""

    def acceptsFirstMouse_(self, event):
        return True

    def resetCursorRects(self):
        self.addCursorRect_cursor_(self.bounds(), NSCursor.crosshairCursor())

    def drawRect_(self, rect):
        NSColor.colorWithWhite_alpha_(1.0, 0.35).setStroke()
        for d in (5, 10):
            p = NSBezierPath.bezierPath()
            p.setLineWidth_(1.2)
            p.moveToPoint_((GRIP - d - 2, 2))
            p.lineToPoint_((GRIP - 2, d + 2))
            p.stroke()

    def mouseDown_(self, event):
        if event.clickCount() == 2:
            if _current:
                _current.reset_frame(size_only=True)
            return
        self._start = (NSEvent.mouseLocation(), self.window().frame())

    def mouseDragged_(self, event):
        (x0, y0), f = self._start
        loc = NSEvent.mouseLocation()
        w = max(MIN_W, f.size.width + loc.x - x0)
        h = max(MIN_H, f.size.height - (loc.y - y0))   # screen y grows upward: dragging down makes it taller
        top = f.origin.y + f.size.height
        self.window().setFrame_display_(NSMakeRect(f.origin.x, top - h, w, h), True)


class _Delegate(NSObject, protocols=[objc.protocolNamed("WKNavigationDelegate"), objc.protocolNamed("WKUIDelegate"),
                                     objc.protocolNamed("WKScriptMessageHandler"), objc.protocolNamed("NSWindowDelegate")]):
    """Sends links to the browser, keeps the panel on our own page, reloads it if the server was down,
    and saves the frame after a move or resize."""

    # links: window.webkit.messageHandlers.stockSeasonality.postMessage({type: "open", url})
    def userContentController_didReceiveScriptMessage_(self, controller, message):
        body = message.body()
        try:
            if body["type"] == "open":
                _open_external(str(body["url"]))
        except (KeyError, TypeError):
            pass

    def webView_didFinishNavigation_(self, web, nav):
        # The page opens links through the bridge and never navigates itself; if it ever ends up elsewhere,
        # send that address to the browser and put the widget back.
        url = str(web.URL().absoluteString() or "") if web.URL() else ""
        if _current and url and not url.startswith(_current.origin):
            _open_external(url)
            _current.reload()

    def webView_createWebViewWithConfiguration_forNavigationAction_windowFeatures_(self, web, config, action, features):
        _open_external(str(action.request().URL().absoluteString() or ""))   # window.open(): use the browser
        return None

    def webView_didFailProvisionalNavigation_withError_(self, web, nav, error):
        self.performSelector_withObject_afterDelay_("retry:", None, 5.0)

    def webViewWebContentProcessDidTerminate_(self, web):
        web.reload()

    def retry_(self, _):
        if _current:
            _current.reload()

    def windowDidMove_(self, note):
        if _current:
            _current.save()

    def windowDidResize_(self, note):
        if _current:
            _current.save()


# ---------------------------------------------------------------- the widget
class DesktopWidget:
    def __init__(self, url: str, state_file: Path):
        global _current
        _current = self
        self.url, self.state_file = url, state_file
        parts = urlsplit(url)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.state = self._load()
        self.panel = self.web = None
        self.delegate = _Delegate.alloc().init()   # kept here: WebKit holds its delegates weakly

    # --- state ----------------------------------------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            return json.loads(self.state_file.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def save(self) -> None:
        if self.panel is not None:
            f = self.panel.frame()
            self.state["frame"] = [round(f.origin.x), round(f.origin.y), round(f.size.width), round(f.size.height)]
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(json.dumps(self.state))
        except OSError as e:
            log.warning("Couldn't save the widget position: %s", e)

    @property
    def visible(self) -> bool:
        return self.state.get("visible", True)

    @property
    def on_top(self) -> bool:
        return self.state.get("on_top", False)

    # --- geometry -------------------------------------------------------------------------------------------------
    @staticmethod
    def _default_frame(w: float = W, h: float = H):
        v = NSScreen.mainScreen().visibleFrame()
        return NSMakeRect(v.origin.x + v.size.width - w - MARGIN, v.origin.y + v.size.height - TOP - h, w, h)

    def _saved_frame(self):
        x, y, w, h = self.state.get("frame") or (None,) * 4
        if w is None:
            return self._default_frame()
        rect = NSMakeRect(x, y, max(w, MIN_W), max(h, MIN_H))
        for s in NSScreen.screens():   # the header must be on some screen (a display may have been unplugged)
            v = s.frame()
            if v.origin.x <= x + 40 <= v.origin.x + v.size.width and v.origin.y <= y + h - 10 <= v.origin.y + v.size.height:
                return rect
        return self._default_frame(rect.size.width, rect.size.height)

    def reset_frame(self, size_only: bool = False) -> None:
        f = self.panel.frame()
        if size_only:
            top = f.origin.y + f.size.height
            self.panel.setFrame_display_(NSMakeRect(f.origin.x, top - H, W, H), True)
        else:
            self.panel.setFrame_display_(self._default_frame(f.size.width, f.size.height), True)
        self.save()

    # --- window -----------------------------------------------------------------------------------------------------
    def _build(self) -> None:
        frame = self._saved_frame()
        p = _Panel.alloc().initWithContentRect_styleMask_backing_defer_(frame, STYLE, 2, False)  # 2 = buffered
        p.setOpaque_(False)
        p.setBackgroundColor_(NSColor.clearColor())
        p.setHasShadow_(True)
        p.setHidesOnDeactivate_(False)
        p.setFloatingPanel_(False)
        p.setReleasedWhenClosed_(False)
        p.setCollectionBehavior_(SPACES)
        p.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
        p.setDelegate_(self.delegate)
        w, h = frame.size.width, frame.size.height

        content = _Content.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        content.setWantsLayer_(True)
        content.layer().setCornerRadius_(RADIUS)
        content.layer().setMasksToBounds_(True)

        blur = NSVisualEffectView.alloc().initWithFrame_(content.bounds())
        blur.setMaterial_(13)        # HUD window
        blur.setBlendingMode_(0)     # behind the window
        blur.setState_(1)            # always active: same look whether or not the panel is focused
        blur.setAutoresizingMask_(SIZABLE)
        content.addSubview_(blur)

        config = WKWebViewConfiguration.alloc().init()
        ucc = WKUserContentController.alloc().init()
        ucc.addScriptMessageHandler_name_(self.delegate, BRIDGE)
        config.setUserContentController_(ucc)
        # Live tab: news streams start (muted) without a click, and the player's fullscreen button works.
        if config.respondsToSelector_("setMediaTypesRequiringUserActionForPlayback:"):
            config.setMediaTypesRequiringUserActionForPlayback_(0)   # WKAudiovisualMediaTypeNone
        if config.preferences().respondsToSelector_("setElementFullscreenEnabled:"):
            config.preferences().setElementFullscreenEnabled_(True)
        web = _WebView.alloc().initWithFrame_configuration_(content.bounds(), config)
        web.setValue_forKey_(False, "drawsBackground")   # transparent page background: the blur shows through
        if web.respondsToSelector_("setUnderPageBackgroundColor:"):
            web.setUnderPageBackgroundColor_(NSColor.clearColor())
        web.setNavigationDelegate_(self.delegate)
        web.setUIDelegate_(self.delegate)
        web.setAutoresizingMask_(SIZABLE)
        content.addSubview_(web)

        strip = _DragStrip.alloc().initWithFrame_(NSMakeRect(0, h - HANDLE, w - OPEN_W, HANDLE))
        strip.setAutoresizingMask_(2 | MIN_Y)    # full width, pinned to the top
        content.addSubview_(strip)
        grip = _Grip.alloc().initWithFrame_(NSMakeRect(w - GRIP, 0, GRIP, GRIP))
        grip.setAutoresizingMask_(MIN_X | MAX_Y)  # pinned to the bottom-right corner
        content.addSubview_(grip)

        p.setContentView_(content)
        self.panel, self.web = p, web
        self._apply_level()
        self.reload()

    def _apply_level(self) -> None:
        self.panel.setLevel_(FLOATING_LEVEL if self.on_top else _desktop_level())

    def reload(self) -> None:
        if self.web is not None:
            self.web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(self.url)))

    def show(self) -> None:
        if self.panel is None:
            self._build()
        self.panel.orderFrontRegardless()   # this app is never active, so plain orderFront wouldn't show it
        self.panel.invalidateShadow()
        self.state["visible"] = True
        self.save()

    def hide(self) -> None:
        if self.panel is not None:
            self.panel.orderOut_(None)
        self.state["visible"] = False
        self.save()

    def set_on_top(self, on: bool) -> None:
        self.state["on_top"] = on
        if self.panel is not None:
            self._apply_level()
            self.panel.orderFrontRegardless()
        self.save()
