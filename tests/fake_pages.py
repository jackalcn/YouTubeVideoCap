"""A page with a player, as a browser's debugging connection tells of it. What videocap.browser_pages asks a browser is
answered here from a list of steps: opening the page comes to the first, and each press of play to the next. Most tests
ask it directly; those that start a browser ask tests/fake_chromium.py, which answers from the same steps.

A step is a JSON object:
  page       what the page tells of itself: see told
  url        where the browser says the page is, when that is not what the page tells
  inside     the same for each page it embeds from its own site or that a script wrote, which a browser counts as part
             of the page
  embedded   the same for each page it embeds from another site, which a browser counts as one of its own
  aim        where play is and what is there, or null when there is nothing to press: a player that does not play,
             unless the step says otherwise. "gone" when the page goes elsewhere just as it is asked
  describe   what the page tells when it is asked what it is made of: see browser_pages.DESCRIBE_SCRIPT
  errors     what the browser tells of errors in the page once it was asked to begin telling, with what there was until
             then: each the name of an event and its parameters
  refused    addresses that the page, or one in it, then asks for and is answered with a check for a person
  tells      what else the browser tells of its own accord by then, such as how something was asked for: see asking
  asks       what goes out when the page is had to ask for its stream once more, or null when the browser answers that
             itself
  again      true: the page itself is answered with a check once more, as when a site does not accept the one before
  popup      true: something was opened in front of the page, which takes every press until it is closed and the page is
             brought back. Or the address that it was opened at
  dialog     true: the page has a dialog open, and until that is answered nothing else is, the press that opened it too
  lasts      seconds after which the next step comes by itself
  replaced   true: the browser has the embedded pages anew, and knows nothing of the sessions they had
  refuses    what a browser says of a page that it cannot open"""

from __future__ import annotations

import json
import time
from typing import Any


AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
AIM = {"x": 500, "y": 300, "playing": False, "frame": None, "target": "div.play-button 80×80", "hit": "div.play-button 80×80"}
PAGE_TARGET = "page-1"


class Silence(Exception):
    """The browser does not answer."""


class Refused(Exception):
    """The browser answers with an error."""


def video(source: str = "blob:https://player.example/1", seconds: Any = 0, size: tuple[float, float] = (800, 450), **more: Any) -> dict[str, Any]:
    """What a page tells of a <video>. `seconds` is -1 for one that is live."""
    return {"source": source, "seconds": seconds, "width": size[0], "height": size[1], "playing": False, "looped": False, "muted": False, **more}


def told(address: str, *videos: dict[str, Any], asked: Any = (), size: tuple[float, float] = (1262, 748), **more: Any) -> dict[str, Any]:
    """What a page tells of itself. `asked` is the playlists it asked for, each an address, or that with the type it was
    answered with. With `silent`, its scripts leave it no time to answer."""
    page = {"address": address, "title": "", "embedded": False, "embedder": "", "loaded": True, "checked": False, "width": size[0], "height": size[1]}
    return {**page, "videos": list(videos), "asked": [[one, ""] if isinstance(one, str) else one for one in asked], **more}


def answered(address: str, checked: bool, kind: str, frame: str = PAGE_TARGET) -> dict[str, Any]:
    """What a browser tells of an answer to what a page, or one that it embeds, asked for. A check for a person says of
    itself that it is one."""
    headers = {"Content-Type": "text/html", **({"CF-Mitigated": "challenge"} if checked else {})}
    response = {"url": address, "status": 403 if checked else 200, "headers": headers}
    return {"method": "Network.responseReceived", "params": {"type": kind, "frameId": frame, "response": response}}


def asking(address: str, document: str, went_out: Any = None, said: Any = None, cookies: Any = (), kind: str = "XHR", method: str = "GET", number: str = "") -> list[dict[str, Any]]:
    """What a browser tells of a request for this address by this page: what the page had it say, and then, unless it
    answers that itself, what went out, with the cookies that it had for it."""
    request = {"url": address, "method": method, "headers": said or {}}
    number = number or address
    events = [{"method": "Network.requestWillBeSent", "params": {"requestId": number, "type": kind, "documentURL": document, "request": request}}]
    if went_out is not None:
        events.append({"method": "Network.requestWillBeSentExtraInfo", "params": {"requestId": number, "headers": went_out, "associatedCookies": list(cookies)}})
    return events


class FakePage:
    def __init__(self, steps: list[dict[str, Any]], clock: Any = time) -> None:
        self.steps = steps
        self.clock = clock
        self.calls: list[tuple[str, dict[str, Any]]] = []
        # When each press that reached the page was made, and how many went to what was in front of it.
        self.pressed_at: list[float] = []
        self.lost = 0
        self.popups: list[str] = []
        self.popup_at: dict[str, str] = {}
        self.in_front = True
        self.dialog = False
        self.told_of_dialogs = False
        self.sessions: dict[str, str] = {}
        self.contexts: list[dict[str, Any]] = []
        # What the browser tells before its next answer, and what it was asked to tell of.
        self.events: list[dict[str, Any]] = []
        self.telling: set[str] = set()
        self.tells_answers = False
        # Each time a page was had to ask for its stream once more: the page, the stream, and how.
        self.asked_again: list[tuple[str, str, str]] = []
        # At none of them yet: a browser starts with an empty page.
        self.at = -1

    def go_on(self) -> None:
        """To the next step, of which the last one has none."""
        if self.at + 1 >= len(self.steps):
            return
        before, around = self.step["page"], {page["address"] for page in self.step.get("embedded", [])}
        self.at += 1
        self.since = self.clock.monotonic()
        page = self.step["page"]
        # The browser tells how what a page asks for is answered, and the page itself, as when a check that was passed
        # gives its place to what was asked for.
        answers = [answered(address, True, "XHR") for address in self.step.get("refused", [])]
        if (page["address"], page["checked"]) != (before["address"], before["checked"]) or self.step.get("again"):
            answers.insert(0, answered(page["address"], page["checked"], "Document"))
        for inside in self.step.get("embedded", []):
            if inside["address"] not in around:
                answers.append(answered(inside["address"], inside["checked"], "Document", inside["address"]))
        if self.tells_answers:
            self.events += [*self.step.get("tells", []), *answers]
        for account in self.telling:
            self.tell_errors(account)
        self.dialog = bool(self.step.get("dialog"))
        if self.step.get("popup"):
            self.popups.append(f"popup-{self.at}")
            self.popup_at[self.popups[-1]] = self.step["popup"] if isinstance(self.step["popup"], str) else ""
            self.in_front = False
        if self.step.get("replaced"):
            self.sessions = {session: target for session, target in self.sessions.items() if target == PAGE_TARGET}

    def tell_errors(self, account: str) -> None:
        self.events += [{"method": name, "params": given} for name, given in self.step.get("errors", []) if name.split(".")[0] == account]

    @property
    def step(self) -> dict[str, Any]:
        return self.steps[self.at] if self.at >= 0 else {"page": told("about:blank"), "aim": None}

    def asked_for(self, method: str) -> list[dict[str, Any]]:
        return [params for name, params in self.calls if name == method]

    def frames(self, target: str) -> list[dict[str, Any]]:
        if target == PAGE_TARGET:
            return [self.step["page"], *self.step.get("inside", [])]
        return [page for page in self.step.get("embedded", []) if page["address"] == target]

    def answer(self, method: str, params: dict[str, Any], session: str = "") -> dict[str, Any]:
        if "lasts" in self.step and self.clock.monotonic() - self.since >= self.step["lasts"]:
            self.go_on()
        self.calls.append((method, params))
        target = ""
        if session:
            target = self.sessions.get(session, "")
            if not target or not self.frames(target):
                raise Refused("Session with given id not found.")
            if method == "Page.handleJavaScriptDialog":
                if not self.dialog or not self.told_of_dialogs:
                    raise Refused("No dialog is showing")
                self.dialog = False
                return {}
            # A page is opened by the browser itself, whatever the one there has to do.
            if (self.frames(target)[0].get("silent") and method != "Page.navigate") or (self.dialog and target == PAGE_TARGET):
                raise Silence
        if method == "Target.getTargets":
            here = {"targetId": PAGE_TARGET, "type": "page", "url": self.step.get("url", self.step["page"]["address"])}
            kinds = {**{name: "page" for name in self.popups}, **{page["address"]: "iframe" for page in self.step.get("embedded", [])}}
            return {"targetInfos": [{"targetId": "worker-1", "type": "worker"}, here, *({"targetId": name, "type": kind, "url": self.popup_at.get(name, name)} for name, kind in kinds.items())]}
        if method == "Target.attachToTarget":
            session = f"session-{len(self.calls)}"
            self.sessions[session] = params["targetId"]
            return {"sessionId": session}
        if method == "Target.closeTarget":
            self.popups.remove(params["targetId"])
            return {"success": True}
        if method == "Page.bringToFront":
            self.in_front = not self.popups
            return {}
        if method == "Page.navigate":
            self.go_on()
            return {"frameId": "0", **({"errorText": self.step["refuses"]} if self.step.get("refuses") else {})}
        if method == "Page.getFrameTree":
            first, *others = [{"frame": {"id": str(index)}} for index, _ in enumerate(self.frames(target))]
            return {"frameTree": {**first, "childFrames": others} if others else first}
        if method == "Page.createIsolatedWorld":
            self.contexts.append(self.frames(target)[int(params["frameId"])])
            return {"executionContextId": len(self.contexts)}
        if method == "Runtime.evaluate":
            asked = params["expression"]
            if asked.startswith("/* look */"):
                value = self.contexts[params["contextId"] - 1]
            elif asked.startswith("/* describe */"):
                value = self.step.get("describe", {})
            elif asked.startswith("/* ask */"):
                document, address, how = json.loads(asked[asked.rindex("})(") + 3 : -1])
                value = self.contexts[params["contextId"] - 1]["address"] == document
                if value:
                    self.asked_again.append((document, address, how))
                    self.events += asking(address, document, self.step.get("asks", {"User-Agent": AGENT}))
            else:
                value = self.step.get("aim", AIM)
            if value == "gone":
                raise Refused("Cannot find context with specified id")
            return {"result": {"type": "string", "value": json.dumps(value)}}
        if method == "Input.dispatchMouseEvent":
            aim = self.step.get("aim", AIM)
            # One click of the left button, where play is: to a page nothing else is a press.
            if params == {"type": "mouseReleased", "x": aim["x"], "y": aim["y"], "button": "left", "clickCount": 1}:
                self.press()
                if self.dialog:
                    raise Silence
            return {}
        if method == "Page.enable":
            self.told_of_dialogs = True
            return {}
        if method == "Network.enable":
            self.tells_answers = self.tells_answers or target == PAGE_TARGET
            return {}
        if method in ("Runtime.enable", "Log.enable"):
            account = method.split(".")[0]
            self.telling.add(account)
            self.tell_errors(account)
            return {}
        if method in ("Browser.setDownloadBehavior", "Storage.setCookies"):
            return {}
        raise Refused(f"'{method}' wasn't found")

    def press(self) -> None:
        if self.in_front:
            self.pressed_at.append(self.clock.monotonic())
            self.go_on()
        else:
            self.lost += 1
