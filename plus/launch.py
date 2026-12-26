"""Entry point for one paired Mac. No credentials, screen or input data are logged."""
import os, sys, re
from pathlib import Path
from types import SimpleNamespace
import time, threading, json, weakref, tempfile
started = time.monotonic()

root = Path(__file__).resolve().parent
state = Path.home() / 'Library/Application Support/iShareScreen Plus Open'
os.environ.update(ISS_MINI_DESKTOP="1", ISS_NATIVE_420="1", ISS_TILES_PER_FRAME="1")
import recovery, scrolling, relay
recovery.install()
scrolling.install()
from isharescreen import cli

def check(*, window=True):
    import glfw, ssl, sqlite3, lzma, VideoToolbox
    import startup_stream, native_display, bridge, dragout, motion, playback, transport
    from isharescreen.proxy.media.vtdecode import VTHevcDecoder
    from isharescreen.proxy.rate_control import RateControl
    from isharescreen.proxy.protocol.srtp import SRTPEncryptor, SRTPDecryptor
    from isharescreen.frontend.desktop import app
    assert all(Path(d).is_relative_to(root.parent) for d in sys.path)
    assert (root / 'Peer.swift').is_file()
    assert (root / 'MicrophonePeer.swift').is_file()
    assert native_display.lib.iss_microphone_permission
    # Load PortAudio without opening an input or output stream.
    import sounddevice
    assert sounddevice.RawInputStream and sounddevice.OutputStream
    estimate = RateControl().estimator
    assert estimate.bwe_kbps == 20000 and estimate.config.floor_kbps == 18000
    assert estimate.config.initial_kbps == 50000 and estimate.config.ceiling_kbps == 65000
    keys = os.urandom(32),os.urandom(14)
    send,recv=SRTPEncryptor(*keys,1),SRTPDecryptor(*keys)
    for payload in (b"startup",os.urandom(1380),b"ok"):
        assert recv.decrypt(send.encrypt(payload))[1]==payload
    import platform
    import wgpu.backends.wgpu_native
    print(f"PASS: {platform.machine()} bundled runtime, media and adaptive 18–65 Mbps video")
    if not window:
        return
    adv=SimpleNamespace(width=1792,height=1120,hidpi_scale=2)
    prepared=playback.prepare(adv)
    w=prepared.prepare_window('iShareScreen Plus',adv)
    assert prepared.matches(prepared.window_format,3584,2240)
    assert not glfw.get_window_attrib(w._window,glfw.VISIBLE)
    import objc
    from shortcuts import Shortcuts,CMD
    owner=bridge.Bridge.__new__(bridge.Bridge)
    owner.cocoa_window=glfw.get_cocoa_window(w._window)
    view=objc.objc_object(c_void_p=owner.cocoa_window)
    assert owner.owns_window(view) and not owner.owns_window(None)
    view.setTitle_("iShareScreen Plus · 同步已连接")
    assert owner.owns_window(view)
    glfw.window_hint(glfw.VISIBLE,False)
    glfw.window_hint(glfw.CLIENT_API,glfw.NO_API)
    other=glfw.create_window(32,32,str(view.title()),None,None)
    assert other and not owner.owns_window(objc.objc_object(c_void_p=glfw.get_cocoa_window(other)))
    glfw.destroy_window(other)
    events=[]
    owner.session=SimpleNamespace(input=SimpleNamespace(key_event=lambda down,symbol:events.append((down,symbol))))
    keys=Shortcuts(owner,lambda:False)
    for code,symbol in ((48,0xff09),(49,32)):
        events.clear()
        assert keys.key(code,CMD,True)
        assert keys.key(code,CMD,False)
        keys.sync(0)
        assert events==[(True,0xffe9),(True,symbol),(False,symbol),(False,0xffe9)]
    owner.focus=False
    assert not keys.eligible()
    print("PASS: bound Cocoa window, renamed window, unrelated window, unfocused window and remote Cmd+Tab / Cmd+Space sequences")
    w.close()
    print('PASS: bundled runtime, bridge, media, hidden 3584x2240 display and adaptive 18–65 Mbps video')

def connect():
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", relay.HOST)
            or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}", relay.LOGIN)):
        raise SystemExit("Invalid remote address or account.")
    # The screen sharing login arrives through the launcher's stdin pipe.
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    relay.install()
    from isharescreen.proxy.session import Session
    from isharescreen.proxy.media.vtdecode import VTHevcDecoder
    import VideoToolbox as vt
    original=Session.get_frame
    build=VTHevcDecoder._build_session_locked
    active={"hw":False,"time":0.}
    if os.environ.get("ISS_MEASURE")=="1":
        # A single replaceable, short-lived snapshot. No screen, clipboard or key data.
        original_start=Session._spawn_threads
        def measure(session):
            for tick in range(720):
                time.sleep(.25 if tick<160 else 1)
                s=session()
                if not s: return
                try:
                    d=s._decoder
                    record=dict(relay.stats)
                    record.update(fps_cap=getattr(s,"_plus_fps_limit",60),
                                  fps_actual=getattr(s,"_plus_actual_fps",0),
                                  presented=getattr(s,"_plus_presented",0))
                    estimator = getattr(s._rctl, 'estimator', None)
                    transit = getattr(estimator, 'transit', None)
                    if transit is not None:
                        stamp, extra, duration = transit.sample
                        record.update(separate_video=True,
                            extra_ms=round(extra*1000, 1) if stamp is not None and time.monotonic()-stamp < 1 else None,
                            peak_extra_ms=round(transit.peak*1000, 1),
                            rate_state=estimator.state, rate_cuts=estimator.decreases)
                    record.update(input_peak=getattr(s.input, 'queue_high_water', 0))
                    record.update(getattr(sys.modules.get("playback"), "stats", {}))
                    sink = getattr(s._audio_callback, '__self__', None)
                    record.update(audio_packets=s._rx_pkts_audio,
                                  audio_played=getattr(sink, '_frames_played', 0),
                                  audio_ready=bool(sink and s._aac is not None),
                                  native_buffers=getattr(d, '_native_display', False))
                    record.update(pid=os.getpid(),t=round(time.monotonic()-started,3),hw=active["hw"],
                        canvas=s.canvas_dims,err=d._decode_errors,good=d.good_counts,loss=s._lost_pkts,
                        expired=getattr(s,"_expired_video",0),drop=s._video_q_dropped,rx=s._rx_bytes_video,
                        q=s._video_q.qsize(),age=round(getattr(s,"_video_queue_age_ms",0),2),
                        bwe=getattr(s._rctl,"last_bwe",None),depth=d.decode_queue_depth)
                    record.update(getattr(sys.modules.get("native_display"),"stats",{}))
                    record["precise"]=getattr(sys.modules.get("motion"),"counts",{}).get("precise",0)
                    record["pointer"]=dict(getattr(sys.modules.get("pointer_guard"),"stats",{}))
                    record["first"]=active.get("first")
                    with tempfile.NamedTemporaryFile(mode="w",dir=state,delete=False) as f:
                        json.dump(record,f)
                    os.replace(f.name,state/"session.json")
                except Exception:
                    if 'f' in locals(): Path(f.name).unlink(missing_ok=True)
                finally:
                    del s
        def spawn(self):
            threading.Thread(target=measure,args=(weakref.ref(self),),daemon=True).start()
            return original_start(self)
        Session._spawn_threads=spawn
    def report_hw(self):
        build(self)
        try:
            result,hw=vt.VTSessionCopyProperty(self._session,vt.kVTDecompressionPropertyKey_UsingHardwareAcceleratedVideoDecoder,None,None)
            active["hw"]=bool(result==0 and hw)
        except Exception:
            active["hw"]=False
    def get(self,index):
        tile=original(self,index)
        t=time.monotonic()
        if tile is not None:
            self._plus_frame_at=t
        if t-active['time']>.8 and (tile is not None or active['time']):
            active.setdefault("first", round(t-started,3))
            active['time']=t
            rate=getattr(self._rctl,'last_bwe',0) or 0
            print("iss-live",int(active['hw']),rate,int(relay.stats.get('assist',False)),self._video_q.qsize(),*self.canvas_dims,getattr(self,"_plus_actual_fps",0),flush=True)
        return tile
    Session.get_frame=get
    VTHevcDecoder._build_session_locked=report_hw
    sys.argv=["iShareScreen Plus","--host",relay.HOST,"-u",relay.LOGIN,"--password-stdin","--no-keyring","--frontend","desktop","--codec","hevc","--chroma","420","--decoder","vt","--no-curtain","--no-dynamic","--no-clipboard","--audio","--no-grab-keyboard","--present-fps","60","--advertise","1792x1120@2"]
    return cli.main()

if sys.argv[1]=='--self-test':
    check()
elif sys.argv[1]=='--runtime-test':
    check(window=False)
elif sys.argv[1]=='--version':
    print('iShareScreen Plus 1.0.15 · macOS 15+')
else:
    raise SystemExit(connect())
