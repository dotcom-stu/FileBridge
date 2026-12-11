package com.filebridge.app;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ListView;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.URLEncoder;
import java.util.ArrayList;
import java.util.Enumeration;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * FileBridge 手机端：
 *  - 自动查找局域网内的电脑（UDP 广播 8764）
 *  - 查看并下载电脑共享的文件（电脑 → 手机，保存到“下载”目录）
 *  - 选择手机文件上传到电脑（手机 → 电脑）
 *  - 支持从相册 / 文件管理器 / 其他 App 直接“分享到 FileBridge”
 */
public class MainActivity extends Activity {

    private static final int REQ_PICK = 1001;
    private static final int REQ_PERM = 1002;
    private static final int DISCOVERY_PORT = 8764;
    private static final int DEFAULT_PORT = 8765;
    private static final int BLUE = Color.parseColor("#1565C0");

    private EditText etAddr, etPin;
    private TextView tvStatus;
    private ProgressBar progress;
    private ArrayAdapter<String> adapter;
    private final List<JSONObject> files = new ArrayList<>();
    private final List<Uri> pendingShare = new ArrayList<>();
    private JSONObject pendingDownload;

    private final ExecutorService uploadPool = Executors.newSingleThreadExecutor();
    private final ExecutorService netPool = Executors.newCachedThreadPool();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private SharedPreferences prefs;

    // ------------------------------------------------------------------ 界面
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences("filebridge", MODE_PRIVATE);
        buildUi();
        etAddr.setText(prefs.getString("addr", ""));
        etPin.setText(prefs.getString("pin", ""));
        if (savedInstanceState == null) handleShareIntent(getIntent());
        if (!etAddr.getText().toString().trim().isEmpty() && !pin().isEmpty()) {
            refreshFiles();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleShareIntent(intent);
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        uploadPool.shutdown();
        netPool.shutdown();
    }

    private int dp(int v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }

    private Button makeButton(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setOnClickListener(l);
        return b;
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(16), dp(12), dp(16), dp(8));

        TextView title = new TextView(this);
        title.setText("手机 ⇄ 电脑 文件互传");
        title.setTextSize(20);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        title.setTextColor(BLUE);
        root.addView(title);

        etAddr = new EditText(this);
        etAddr.setHint("电脑地址，如 192.168.1.5:8765");
        etAddr.setSingleLine(true);
        etAddr.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        root.addView(etAddr);

        etPin = new EditText(this);
        etPin.setHint("配对码（电脑端显示的 6 位数字）");
        etPin.setSingleLine(true);
        etPin.setInputType(InputType.TYPE_CLASS_NUMBER);
        root.addView(etPin);

        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams half = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        row.addView(makeButton("🔍 自动查找电脑", v -> discover()), half);
        row.addView(makeButton("🔗 连接 / 刷新", v -> refreshFiles()), new LinearLayout.LayoutParams(half));
        root.addView(row);

        Button send = makeButton("📤 选择手机文件 发送到电脑", v -> pickFiles());
        send.setTextSize(16);
        root.addView(send);

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(1000);
        progress.setVisibility(View.GONE);
        root.addView(progress);

        tvStatus = new TextView(this);
        tvStatus.setPadding(0, dp(6), 0, dp(6));
        tvStatus.setText("请先点“自动查找电脑”，或手动输入电脑端显示的地址。");
        root.addView(tvStatus);

        TextView label = new TextView(this);
        label.setText("📥 电脑共享的文件（点击下载到手机“下载”目录）");
        label.setTypeface(Typeface.DEFAULT_BOLD);
        label.setPadding(0, dp(6), 0, dp(4));
        root.addView(label);

        ListView lv = new ListView(this);
        adapter = new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, new ArrayList<>());
        lv.setAdapter(adapter);
        lv.setOnItemClickListener((parent, view, position, id) -> {
            if (position < files.size()) download(files.get(position));
        });
        TextView empty = new TextView(this);
        empty.setText("（暂无文件。在电脑端点“添加文件”后，这里点“连接 / 刷新”）");
        empty.setGravity(Gravity.CENTER);
        empty.setPadding(0, dp(24), 0, 0);
        root.addView(empty);
        lv.setEmptyView(empty);
        root.addView(lv, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        setContentView(root);
    }

    private void setStatus(String s) {
        tvStatus.setText(s);
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    // ------------------------------------------------------------------ 地址 / 配对码
    private String pin() {
        return etPin.getText().toString().trim();
    }

    private String baseUrl() {
        String a = etAddr.getText().toString().trim();
        if (a.isEmpty()) return null;
        if (!a.startsWith("http://") && !a.startsWith("https://")) a = "http://" + a;
        while (a.endsWith("/")) a = a.substring(0, a.length() - 1);
        try {
            if (new URL(a).getPort() == -1) a = a + ":" + DEFAULT_PORT;
        } catch (Exception ignore) {
        }
        return a;
    }

    private boolean checkInputs() {
        if (baseUrl() == null) {
            toast("请先填写电脑地址，或点“自动查找电脑”");
            return false;
        }
        if (pin().isEmpty()) {
            toast("请输入电脑端显示的配对码");
            etPin.requestFocus();
            return false;
        }
        prefs.edit().putString("addr", etAddr.getText().toString().trim()).putString("pin", pin()).apply();
        return true;
    }

    private HttpURLConnection open(String url, String method) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(5000);
        c.setReadTimeout(60000);
        c.setRequestProperty("X-Pin", pin());
        return c;
    }

    private static String readAll(InputStream in) throws IOException {
        ByteArrayOutputStream bo = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int r;
        while ((r = in.read(buf)) != -1) bo.write(buf, 0, r);
        in.close();
        return bo.toString("UTF-8");
    }

    private static String human(long n) {
        if (n < 1024) return n + " B";
        double v = n;
        String[] u = {"KB", "MB", "GB", "TB"};
        int i = -1;
        do {
            v /= 1024;
            i++;
        } while (v >= 1024 && i < u.length - 1);
        return String.format(Locale.US, "%.1f %s", v, u[i]);
    }

    private static String friendlyError(Exception e) {
        String m = e.getMessage();
        if (e instanceof SocketTimeoutException) m = "连接超时";
        return (m == null ? e.getClass().getSimpleName() : m)
                + "\n请确认：① 手机和电脑在同一 Wi-Fi；② 电脑端 FileBridge 已打开；③ Windows 防火墙已允许 FileBridge。";
    }

    // ------------------------------------------------------------------ 自动查找电脑
    private void discover() {
        setStatus("正在局域网中查找电脑…");
        netPool.execute(() -> {
            final List<String> addrs = new ArrayList<>();
            final List<String> labels = new ArrayList<>();
            try (DatagramSocket s = new DatagramSocket()) {
                s.setBroadcast(true);
                s.setSoTimeout(500);
                byte[] msg = "FILEBRIDGE_DISCOVER".getBytes("UTF-8");
                List<InetAddress> targets = broadcastTargets();
                for (int round = 0; round < 2; round++) {
                    for (InetAddress t : targets) {
                        try {
                            s.send(new DatagramPacket(msg, msg.length, t, DISCOVERY_PORT));
                        } catch (Exception ignore) {
                        }
                    }
                }
                long end = System.currentTimeMillis() + 2500;
                byte[] buf = new byte[512];
                while (System.currentTimeMillis() < end) {
                    DatagramPacket p = new DatagramPacket(buf, buf.length);
                    try {
                        s.receive(p);
                    } catch (SocketTimeoutException te) {
                        continue;
                    }
                    String txt = new String(p.getData(), 0, p.getLength(), "UTF-8").trim();
                    if (!txt.startsWith("FILEBRIDGE|")) continue;
                    String[] parts = txt.split("\\|");
                    String port = parts.length > 1 ? parts[1].trim() : String.valueOf(DEFAULT_PORT);
                    String addr = p.getAddress().getHostAddress() + ":" + port;
                    if (addrs.contains(addr)) continue;
                    addrs.add(addr);
                    labels.add((parts.length > 2 ? parts[2] : "电脑") + "   " + addr);
                }
            } catch (Exception e) {
                ui.post(() -> setStatus("查找失败：" + e.getMessage()));
                return;
            }
            ui.post(() -> onDiscovered(addrs, labels));
        });
    }

    private static List<InetAddress> broadcastTargets() {
        List<InetAddress> list = new ArrayList<>();
        try {
            list.add(InetAddress.getByName("255.255.255.255"));
            Enumeration<NetworkInterface> en = NetworkInterface.getNetworkInterfaces();
            while (en != null && en.hasMoreElements()) {
                NetworkInterface ni = en.nextElement();
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                    InetAddress b = ia.getBroadcast();
                    if (b instanceof Inet4Address && !list.contains(b)) list.add(b);
                }
            }
        } catch (Exception ignore) {
        }
        return list;
    }

    private void onDiscovered(List<String> addrs, List<String> labels) {
        if (addrs.isEmpty()) {
            setStatus("没有找到电脑。\n请确认电脑端已打开、两者在同一 Wi-Fi；也可以直接输入电脑端显示的地址。");
            return;
        }
        if (addrs.size() == 1) {
            useAddress(addrs.get(0));
            return;
        }
        new AlertDialog.Builder(this)
                .setTitle("找到多台电脑，请选择")
                .setItems(labels.toArray(new String[0]), (d, which) -> useAddress(addrs.get(which)))
                .show();
    }

    private void useAddress(String addr) {
        etAddr.setText(addr);
        prefs.edit().putString("addr", addr).apply();
        if (pin().isEmpty()) {
            setStatus("已找到电脑：" + addr + "\n请输入电脑端显示的配对码，然后点“连接 / 刷新”。");
            etPin.requestFocus();
        } else {
            refreshFiles();
        }
    }

    // ------------------------------------------------------------------ 文件列表（电脑 → 手机）
    private void refreshFiles() {
        if (!checkInputs()) return;
        final String base = baseUrl();
        setStatus("正在连接 " + base + " …");
        netPool.execute(() -> {
            try {
                HttpURLConnection c = open(base + "/api/files", "GET");
                int code = c.getResponseCode();
                if (code == 401) throw new IOException("配对码错误，请核对电脑端显示的配对码");
                if (code != 200) throw new IOException("服务器返回 HTTP " + code);
                JSONArray arr = new JSONObject(readAll(c.getInputStream())).getJSONArray("files");
                c.disconnect();
                final List<JSONObject> list = new ArrayList<>();
                for (int i = 0; i < arr.length(); i++) list.add(arr.getJSONObject(i));
                ui.post(() -> {
                    files.clear();
                    files.addAll(list);
                    adapter.clear();
                    for (JSONObject f : list) {
                        adapter.add("📄 " + f.optString("name") + "\n      " + human(f.optLong("size")));
                    }
                    adapter.notifyDataSetChanged();
                    setStatus("✅ 已连接电脑，共享文件 " + list.size() + " 个。点击文件即可下载。");
                    if (!pendingShare.isEmpty()) {
                        List<Uri> todo = new ArrayList<>(pendingShare);
                        pendingShare.clear();
                        uploadUris(todo);
                    }
                });
            } catch (Exception e) {
                ui.post(() -> setStatus("❌ 连接失败：" + friendlyError(e)));
            }
        });
    }

    private void download(JSONObject f) {
        if (!checkInputs()) return;
        if (Build.VERSION.SDK_INT < 29
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
            pendingDownload = f;
            requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, REQ_PERM);
            return;
        }
        try {
            String name = f.optString("name", "file");
            String url = baseUrl() + "/download?id=" + URLEncoder.encode(f.optString("id"), "UTF-8")
                    + "&pin=" + URLEncoder.encode(pin(), "UTF-8");
            DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
            r.addRequestHeader("X-Pin", pin());
            r.setTitle(name);
            r.setDescription("FileBridge：从电脑下载");
            r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, safeName(name));
            DownloadManager dm = (DownloadManager) getSystemService(Context.DOWNLOAD_SERVICE);
            dm.enqueue(r);
            toast("开始下载：" + name);
            setStatus("⬇️ 正在下载 " + name + "\n完成后在通知栏或手机“下载 / Download”文件夹中查看。");
        } catch (Exception e) {
            setStatus("❌ 下载失败：" + e.getMessage());
        }
    }

    private static String safeName(String n) {
        String s = n.replaceAll("[\\\\/:*?\"<>|\\p{Cntrl}]", "_").trim();
        return s.isEmpty() ? "file" : s;
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_PERM) {
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED && pendingDownload != null) {
                download(pendingDownload);
            } else {
                toast("没有存储权限，无法保存文件");
            }
            pendingDownload = null;
        }
    }

    // ------------------------------------------------------------------ 上传（手机 → 电脑）
    private void pickFiles() {
        if (!checkInputs()) return;
        Intent i = new Intent(Intent.ACTION_GET_CONTENT);
        i.setType("*/*");
        i.addCategory(Intent.CATEGORY_OPENABLE);
        i.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        startActivityForResult(Intent.createChooser(i, "选择要发送到电脑的文件"), REQ_PICK);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQ_PICK || resultCode != RESULT_OK || data == null) return;
        List<Uri> uris = new ArrayList<>();
        if (data.getClipData() != null) {
            for (int i = 0; i < data.getClipData().getItemCount(); i++) {
                uris.add(data.getClipData().getItemAt(i).getUri());
            }
        } else if (data.getData() != null) {
            uris.add(data.getData());
        }
        if (!uris.isEmpty()) uploadUris(uris);
    }

    @SuppressWarnings("deprecation")
    private void handleShareIntent(Intent intent) {
        if (intent == null) return;
        List<Uri> uris = new ArrayList<>();
        if (Intent.ACTION_SEND.equals(intent.getAction())) {
            Uri u = intent.getParcelableExtra(Intent.EXTRA_STREAM);
            if (u != null) uris.add(u);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(intent.getAction())) {
            ArrayList<Uri> list = intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM);
            if (list != null) uris.addAll(list);
        }
        if (uris.isEmpty()) return;
        intent.setAction(Intent.ACTION_MAIN); // 避免旋转屏幕后重复上传
        if (baseUrl() == null || pin().isEmpty()) {
            pendingShare.addAll(uris);
            setStatus("收到 " + uris.size() + " 个待发送文件。\n请先填写电脑地址和配对码，点“连接 / 刷新”后会自动发送。");
        } else {
            uploadUris(uris);
        }
    }

    private String[] queryNameAndSize(Uri uri) {
        String name = null;
        long size = -1;
        try (Cursor c = getContentResolver().query(uri, null, null, null, null)) {
            if (c != null && c.moveToFirst()) {
                int ni = c.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                int si = c.getColumnIndex(OpenableColumns.SIZE);
                if (ni >= 0) name = c.getString(ni);
                if (si >= 0 && !c.isNull(si)) size = c.getLong(si);
            }
        } catch (Exception ignore) {
        }
        if (name == null || name.isEmpty()) {
            name = uri.getLastPathSegment();
            if (name == null || name.isEmpty()) name = "file_" + System.currentTimeMillis();
            int slash = name.lastIndexOf('/');
            if (slash >= 0) name = name.substring(slash + 1);
        }
        return new String[]{name, String.valueOf(size)};
    }

    private void uploadUris(final List<Uri> uris) {
        if (!checkInputs()) return;
        final String base = baseUrl();
        progress.setVisibility(View.VISIBLE);
        progress.setProgress(0);
        setStatus("准备发送 " + uris.size() + " 个文件…");
        uploadPool.execute(() -> {
            // 先校验配对码，避免传了一半才发现错误
            try {
                HttpURLConnection c = open(base + "/api/files", "GET");
                int code = c.getResponseCode();
                c.disconnect();
                if (code == 401) throw new IOException("配对码错误，请核对电脑端显示的配对码");
                if (code != 200) throw new IOException("服务器返回 HTTP " + code);
            } catch (Exception e) {
                ui.post(() -> {
                    progress.setVisibility(View.GONE);
                    setStatus("❌ 发送失败：" + friendlyError(e));
                });
                return;
            }

            int ok = 0;
            StringBuilder errors = new StringBuilder();
            for (int idx = 0; idx < uris.size(); idx++) {
                Uri uri = uris.get(idx);
                String[] ns = queryNameAndSize(uri);
                final String name = ns[0];
                final long size = Long.parseLong(ns[1]);
                final String head = "📤 正在发送 (" + (idx + 1) + "/" + uris.size() + ")：" + name;
                ui.post(() -> {
                    setStatus(head);
                    progress.setProgress(0);
                });
                HttpURLConnection c = null;
                try {
                    c = open(base + "/upload", "POST");
                    c.setDoOutput(true);
                    c.setRequestProperty("Content-Type", "application/octet-stream");
                    c.setRequestProperty("X-Filename", URLEncoder.encode(name, "UTF-8"));
                    c.setChunkedStreamingMode(256 * 1024);
                    long sent = 0, lastUi = 0;
                    try (InputStream in = getContentResolver().openInputStream(uri);
                         OutputStream out = c.getOutputStream()) {
                        if (in == null) throw new IOException("无法读取文件");
                        byte[] buf = new byte[256 * 1024];
                        int r;
                        while ((r = in.read(buf)) != -1) {
                            out.write(buf, 0, r);
                            sent += r;
                            long now = System.currentTimeMillis();
                            if (now - lastUi > 150) {
                                lastUi = now;
                                final long s = sent;
                                ui.post(() -> {
                                    if (size > 0) {
                                        progress.setProgress((int) (s * 1000 / size));
                                        setStatus(head + "\n" + human(s) + " / " + human(size));
                                    } else {
                                        setStatus(head + "\n已发送 " + human(s));
                                    }
                                });
                            }
                        }
                    }
                    int code = c.getResponseCode();
                    if (code == 401) throw new IOException("配对码错误");
                    if (code != 200) throw new IOException("HTTP " + code);
                    readAll(c.getInputStream());
                    ok++;
                } catch (Exception e) {
                    errors.append("\n• ").append(name).append("：").append(e.getMessage());
                } finally {
                    if (c != null) c.disconnect();
                }
            }
            final int okCount = ok;
            final String err = errors.toString();
            ui.post(() -> {
                progress.setProgress(1000);
                progress.setVisibility(View.GONE);
                String msg = (okCount == uris.size() ? "✅ " : "⚠️ ") + "发送完成：成功 " + okCount + " / " + uris.size()
                        + " 个，已保存到电脑的接收文件夹。";
                if (!err.isEmpty()) msg += "\n失败：" + err;
                setStatus(msg);
                toast("发送完成：" + okCount + " / " + uris.size());
            });
        });
    }
}
