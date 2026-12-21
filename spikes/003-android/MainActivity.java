package cn.xjann.remoteprobe;

import android.app.Activity;
import android.os.Bundle;
import android.text.InputType;
import android.widget.*;
import android.view.*;
import org.webrtc.*;
import org.json.JSONObject;
import com.neovisionaries.ws.client.*;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.*;

public final class MainActivity extends Activity {
    private static final String HOST = "hs.xjann.cn";
    private EditText input;
    private TextView status;
    private Button click;
    private SurfaceViewRenderer surface;
    private PeerConnectionFactory factory;
    private EglBase egl;
    private WebSocket socket;
    private PeerConnection peer;
    private DataChannel channel;
    private VideoTrack track;
    private int revision;
    private boolean retried, answered, installed;
    private String turnPassword;
    private void show(String message) { status.setText(message); }
    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(24, 72, 24, 24);
        setContentView(layout);
        input = new EditText(this);
        input.setHint("粘贴临时测试码");
        input.setSingleLine();
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        layout.addView(input);
        Button start = new Button(this);
        start.setText("连接／重新连接");
        layout.addView(start);
        status = new TextView(this);
        layout.addView(status);
        surface = new SurfaceViewRenderer(this);
        layout.addView(surface, new LinearLayout.LayoutParams(-1, 0, 1));
        click = new Button(this);
        click.setText("点击 Windows 测试按钮");
        click.setEnabled(false);
        layout.addView(click);
        PeerConnectionFactory.initialize(PeerConnectionFactory.InitializationOptions.builder(this).createInitializationOptions());
        egl = EglBase.create();
        surface.init(egl.getEglBaseContext(), null);
        factory = PeerConnectionFactory.builder().setVideoDecoderFactory(new DefaultVideoDecoderFactory(egl.getEglBaseContext())).createPeerConnectionFactory();
        start.setOnClickListener(v -> connect());
        click.setOnClickListener(v -> {
            if (channel != null && channel.state() == DataChannel.State.OPEN && !channel.send(new DataChannel.Buffer(ByteBuffer.wrap("fixture:click".getBytes(StandardCharsets.UTF_8)), false))) show("发送失败");
        });
    }
    private void connect() {
        String code = input.getText().toString().trim();
        if (!code.matches("[a-f0-9]{48}:wanprobe:[a-f0-9]{48}")) { show("测试码格式不对"); return; }
        close();
        String[] fields = code.split(":");
        turnPassword = fields[2];
        input.setText("");
        show("连接信令中");
        try {
            socket = new WebSocketFactory().setConnectionTimeout(8000).setVerifyHostname(true)
                .createSocket("wss://" + HOST + ":18765/signal?role=viewer&token=" + fields[0]);
            socket.addListener(new WebSocketAdapter() {
                @Override public void onTextMessage(WebSocket ws, String text) { runOnUiThread(() -> { if (socket == ws) signal(text); }); }
                @Override public void onDisconnected(WebSocket ws, WebSocketFrame server, WebSocketFrame client, boolean remote) { runOnUiThread(() -> { if (socket == ws) { close(); show("信令已断开"); } }); }
                @Override public void onConnectError(WebSocket ws, WebSocketException ex) { runOnUiThread(() -> { if (socket == ws) { close(); show("信令连接失败"); } }); }
            });
            socket.connectAsynchronously();
        } catch (Exception e) { close(); show("无法启动连接"); }
    }
    private void signal(String text) {
        try {
            JSONObject msg = new JSONObject(text);
            switch (msg.optString("type")) {
                case "waiting": show("等待 Windows 端"); break;
                case "ready": show("已配对，等待画面"); break;
                case "peer-left": close(); show("Windows 端已退出"); break;
                case "offer":
                    boolean retry = Boolean.TRUE.equals(msg.opt("retry"));
                    if (retry && !retried) { resetPeer(); retried = true; }
                    if (retry != retried || peer != null) return;
                    begin(msg.getString("sdp")); break;
                default: break;
            }
        } catch (Exception e) { close(); show("协商失败"); }
    }
    private void begin(String sdp) {
        final int r = ++revision;
        show(retried ? "直连未成功，尝试 TCP TURN" : "尝试直连");
        PeerConnection.IceServer ice = retried
            ? PeerConnection.IceServer.builder("turn:" + HOST + ":18766?transport=tcp").setUsername("wanprobe").setPassword(turnPassword).createIceServer()
            : PeerConnection.IceServer.builder("stun:" + HOST + ":18766").createIceServer();
        PeerConnection.RTCConfiguration config = new PeerConnection.RTCConfiguration(Collections.singletonList(ice));
        config.sdpSemantics = PeerConnection.SdpSemantics.UNIFIED_PLAN;
        config.iceTransportsType = retried ? PeerConnection.IceTransportsType.RELAY : PeerConnection.IceTransportsType.ALL;
        peer = factory.createPeerConnection(config, new PeerConnection.Observer() {
            public void onSignalingChange(PeerConnection.SignalingState s) {}
            public void onIceConnectionChange(PeerConnection.IceConnectionState s) { if (s == PeerConnection.IceConnectionState.FAILED) runOnUiThread(() -> { if (revision == r) show(retried ? "TCP TURN 失败" : "直连未通，等待回退"); }); }
            public void onIceConnectionReceivingChange(boolean v) {}
            public void onIceGatheringChange(PeerConnection.IceGatheringState s) { if (s == PeerConnection.IceGatheringState.COMPLETE) runOnUiThread(() -> publish(r)); }
            public void onIceCandidate(IceCandidate c) {}
            public void onIceCandidatesRemoved(IceCandidate[] c) {}
            public void onAddStream(MediaStream s) {}
            public void onRemoveStream(MediaStream s) {}
            public void onRenegotiationNeeded() {}
            public void onTrack(RtpTransceiver t) {
                MediaStreamTrack media = t.getReceiver().track();
                runOnUiThread(() -> { if (revision == r && media instanceof VideoTrack) { if (track != null) track.removeSink(surface); track = (VideoTrack) media; track.addSink(surface); } });
            }
            public void onDataChannel(DataChannel dc) { runOnUiThread(() -> {
                if (revision != r || channel != null || !"probe".equals(dc.label())) return;
                channel = dc;
                dc.registerObserver(new DataChannel.Observer() {
                    public void onBufferedAmountChange(long v) {}
                    public void onMessage(DataChannel.Buffer b) {}
                    public void onStateChange() { runOnUiThread(() -> refresh(r, dc)); }
                });
                refresh(r, dc);
            }); }
        });
        if (peer == null) throw new IllegalStateException();
        peer.setRemoteDescription(new Step(r, () -> peer.createAnswer(new Step(r, null) {
            @Override public void onCreateSuccess(SessionDescription d) { runOnUiThread(() -> {
                if (revision == r) peer.setLocalDescription(new Step(r, () -> { installed = true; publish(r); }), d);
            }); }
        }, new MediaConstraints())), new SessionDescription(SessionDescription.Type.OFFER, sdp));
        surface.postDelayed(() -> { if (revision == r && !answered) { close(); show("ICE 收集超时"); } }, 15000);
    }
    private void refresh(int r, DataChannel dc) {
        if (revision != r || channel != dc) return;
        boolean open = dc.state() == DataChannel.State.OPEN;
        click.setEnabled(open);
        if (open) show(retried ? "TCP TURN 已连通，可点击" : "直连已连通，可点击");
    }
    private void publish(int r) {
        if (revision != r || peer == null || socket == null || !installed || answered || peer.iceGatheringState() != PeerConnection.IceGatheringState.COMPLETE) return;
        try {
            JSONObject answer = new JSONObject().put("type", "answer").put("sdp", peer.getLocalDescription().description);
            if (retried) answer.put("retry", true);
            answered = true;
            socket.sendText(answer.toString());
        } catch (Exception e) { close(); show("无法发送协商回执"); }
    }
    private class Step implements SdpObserver {
        final int r; final Runnable done;
        Step(int r, Runnable done) { this.r = r; this.done = done; }
        public void onCreateSuccess(SessionDescription d) {}
        public void onSetSuccess() { if (done != null) runOnUiThread(() -> { if (revision == r) done.run(); }); }
        private void fail() { runOnUiThread(() -> { if (revision == r) { close(); show("协商失败"); } }); }
        public void onCreateFailure(String e) { fail(); }
        public void onSetFailure(String e) { fail(); }
    }
    private void resetPeer() {
        ++revision;
        click.setEnabled(false);
        if (track != null) { track.removeSink(surface); track = null; }
        if (channel != null) { channel.unregisterObserver(); channel.dispose(); channel = null; }
        if (peer != null) { peer.dispose(); peer = null; }
        surface.clearImage();
        installed = answered = false;
    }
    private void close() {
        resetPeer();
        retried = false;
        turnPassword = null;
        WebSocket ws = socket;
        socket = null;
        if (ws != null) ws.disconnect();
    }
    @Override protected void onDestroy() {
        close();
        surface.release();
        factory.dispose();
        egl.release();
        super.onDestroy();
    }
}
