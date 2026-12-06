package io.github.cookiezalea.jmreader;

import android.app.Activity;
import android.content.res.AssetManager;
import android.content.Intent;
import android.graphics.Color;
import android.net.Uri;
import android.net.ConnectivityManager;
import android.net.ProxyInfo;
import android.text.TextUtils;
import android.os.Build;
import android.os.Bundle;
import android.system.Os;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.webkit.DownloadListener;
import android.widget.FrameLayout;
import android.widget.TextView;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class ReaderActivity extends Activity {
    private static final ExecutorService STARTUP = Executors.newSingleThreadExecutor();
    private FrameLayout root;
    private TextView status;
    private WebView web;
    private View fullscreenView;
    private WebChromeClient.CustomViewCallback fullscreenCallback;
    private int previousUiFlags;
    private static final int SAVE_DOWNLOAD = 7301;
    private String pendingDownloadUrl;
    private String pendingDownloadName;

    @Override protected void onCreate(Bundle savedState) {
        super.onCreate(savedState);
        root = new FrameLayout(this);
        root.setBackgroundColor(Color.WHITE);
        if (Build.VERSION.SDK_INT >= 30) getWindow().setDecorFitsSystemWindows(false);
        root.setOnApplyWindowInsetsListener((view, insets) -> {
            if (fullscreenView == null)
                view.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                        insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            else view.setPadding(0, 0, 0, 0);
            return insets.consumeSystemWindowInsets();
        });
        status = new TextView(this);
        status.setGravity(Gravity.CENTER);
        status.setText("正在打开阅读器…");
        root.addView(status);
        setContentView(root);
        STARTUP.execute(this::startReader);
    }

    private void startReader() {
        try {
            File directory = new File(getFilesDir(), "reader");
            File assetsDir = new File(directory, "web");
            if (!assetsDir.isDirectory() && !assetsDir.mkdirs())
                throw new IllegalStateException("Cannot create reader directory");
            AssetManager assets = getAssets();
            for (String filename : assets.list("web")) {
                File temp = new File(assetsDir, filename + ".new");
                try (InputStream input = assets.open("web/" + filename);
                     FileOutputStream output = new FileOutputStream(temp)) {
                    byte[] buffer = new byte[16384];
                    int count;
                    while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
                }
                Os.rename(temp.getPath(), new File(assetsDir, filename).getPath());
            }
            if (!Python.isStarted()) Python.start(new AndroidPlatform(getApplicationContext()));
            ConnectivityManager network = getSystemService(ConnectivityManager.class);
            ProxyInfo proxy = network == null ? null : network.getDefaultProxy();
            String proxyUrl = "", bypass = "";
            if (proxy != null && proxy.getHost() != null && !proxy.getHost().isEmpty() && proxy.getPort() > 0) {
                proxyUrl = "http://" + proxy.getHost() + ":" + proxy.getPort();
                bypass = TextUtils.join(",", proxy.getExclusionList());
            }
            String result = Python.getInstance().getModule("mobile_backend")
                    .callAttr("start", directory.getPath(), proxyUrl, bypass).toString();
            JSONObject session = new JSONObject(result);
            String url = session.getString("url");
            String token = session.getString("token");
            runOnUiThread(() -> openReader(url, token));
        } catch (Exception error) {
            android.util.Log.e("JMComicReader", "Cannot start local reader", error);
            runOnUiThread(() -> {
                if (isDestroyed()) return;
                status.setText("阅读器未启动。点此重试");
                status.setOnClickListener(view -> {
                    status.setOnClickListener(null);
                    status.setText("正在打开阅读器…");
                    STARTUP.execute(this::startReader);
                });
            });
        }
    }

    private void openReader(String url, String token) {
        if (isDestroyed() || isFinishing()) return;
        final Uri origin = Uri.parse(url);
        web = new WebView(this);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri dest = request.getUrl();
                return !origin.getScheme().equals(dest.getScheme()) || !origin.getAuthority().equals(dest.getAuthority());
            }
            @Override public void onPageFinished(WebView view, String address) {
                status.setVisibility(View.GONE);
            }
        });
        web.setDownloadListener((address, userAgent, contentDisposition, mimeType, contentLength) -> {
            Uri download = Uri.parse(address);
            if (!origin.getScheme().equals(download.getScheme()) || !origin.getAuthority().equals(download.getAuthority())) return;
            pendingDownloadUrl = address;
            pendingDownloadName = downloadName(contentDisposition, download.getLastPathSegment());
            Intent create = new Intent(Intent.ACTION_CREATE_DOCUMENT);
            create.addCategory(Intent.CATEGORY_OPENABLE);
            create.setType("application/vnd.comicbook+zip");
            create.putExtra(Intent.EXTRA_TITLE, pendingDownloadName);
            startActivityForResult(create, SAVE_DOWNLOAD);
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onShowCustomView(View view, CustomViewCallback callback) {
                if (fullscreenView != null) { callback.onCustomViewHidden(); return; }
                fullscreenView = view;
                fullscreenCallback = callback;
                previousUiFlags = getWindow().getDecorView().getSystemUiVisibility();
                getWindow().addFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
                getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_FULLSCREEN |
                        View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY);
                web.setVisibility(View.GONE);
                root.addView(view);
                root.requestApplyInsets();
            }
            @Override public void onHideCustomView() { leaveFullscreen(); }
        });
        root.addView(web, 0);
        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(web, false);
        cookies.setCookie(url, "jmreader_access=" + token + "; HttpOnly; SameSite=Strict; Path=/", accepted -> {
            if (isDestroyed() || isFinishing()) return;
            if (accepted) web.loadUrl(url);
            else status.setText("无法建立本地阅读会话，请重新打开应用。");
        });
    }

    private String downloadName(String disposition, String fallback) {
        if (disposition != null) {
            java.util.regex.Matcher matcher = java.util.regex.Pattern.compile("filename\\*=UTF-8''([^;]+)", java.util.regex.Pattern.CASE_INSENSITIVE).matcher(disposition);
            if (matcher.find()) {
                try { return URLDecoder.decode(matcher.group(1), StandardCharsets.UTF_8.name()); }
                catch (Exception ignored) { }
            }
        }
        return fallback == null || fallback.isEmpty() ? "chapter.cbz" : fallback;
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != SAVE_DOWNLOAD || resultCode != RESULT_OK || data == null || data.getData() == null) return;
        Uri destination = data.getData();
        String address = pendingDownloadUrl;
        String name = pendingDownloadName;
        pendingDownloadUrl = null;
        pendingDownloadName = null;
        STARTUP.execute(() -> copyDownload(address, destination, name));
    }

    private void copyDownload(String address, Uri destination, String name) {
        try {
            HttpURLConnection connection = (HttpURLConnection) new URL(address).openConnection();
            connection.setConnectTimeout(15000);
            connection.setReadTimeout(60000);
            connection.setRequestProperty("Cookie", CookieManager.getInstance().getCookie(address));
            connection.connect();
            if (connection.getResponseCode() < 200 || connection.getResponseCode() >= 300)
                throw new IllegalStateException("HTTP " + connection.getResponseCode());
            try (InputStream input = connection.getInputStream();
                 OutputStream output = getContentResolver().openOutputStream(destination, "w")) {
                if (output == null) throw new IllegalStateException("Cannot open the selected file");
                byte[] buffer = new byte[32768];
                int count;
                while ((count = input.read(buffer)) != -1) output.write(buffer, 0, count);
            } finally {
                connection.disconnect();
            }
            runOnUiThread(() -> android.widget.Toast.makeText(this, "已保存 " + name, android.widget.Toast.LENGTH_LONG).show());
        } catch (Exception error) {
            android.util.Log.e("JMComicReader", "Cannot save chapter", error);
            runOnUiThread(() -> android.widget.Toast.makeText(this, "下载失败，请重试。", android.widget.Toast.LENGTH_LONG).show());
        }
    }

    private void leaveFullscreen() {
        if (fullscreenView == null) return;
        root.removeView(fullscreenView);
        fullscreenView = null;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_FULLSCREEN);
        getWindow().getDecorView().setSystemUiVisibility(previousUiFlags);
        web.setVisibility(View.VISIBLE);
        root.requestApplyInsets();
        WebChromeClient.CustomViewCallback callback = fullscreenCallback;
        fullscreenCallback = null;
        callback.onCustomViewHidden();
    }

    @Override public void onBackPressed() {
        if (fullscreenView != null) { leaveFullscreen(); return; }
        if (web == null) { super.onBackPressed(); return; }
        web.evaluateJavascript("(function(){const s=document.querySelector('#sheet');" +
                "if(s&&!s.hidden){document.querySelector('#sheet-close').click();return true;}" +
                "if(!document.querySelector('#reader').hidden){document.querySelector('#reader-close').click();return true;}" +
                "return false;})()", handled -> {
            if (isDestroyed() || isFinishing() || "true".equals(handled)) return;
            if (web.canGoBack()) web.goBack(); else finish();
        });
    }

    @Override protected void onDestroy() {
        if (fullscreenView != null) leaveFullscreen();
        if (web != null) {
            root.removeView(web);
            web.destroy();
        }
        super.onDestroy();
    }
}

