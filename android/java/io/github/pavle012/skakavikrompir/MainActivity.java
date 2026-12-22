package io.github.pavle012.skakavikrompir;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.HashMap;
import java.util.Map;

/**
 * The browser version of the game in a full-screen WebView, with every file it needs inside the APK.
 * Requests for those files are answered from the assets, so the game starts without any network.
 */
public class MainActivity extends Activity {
    private static final String HOST = "appassets.androidplatform.net";
    private static final String CDN_HOST = "pygame-web.github.io";
    private static final int PICK_FILE = 1;

    private WebView web;
    private ValueCallback<Uri[]> fileCallback;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);

        web = new WebView(this);
        web.setBackgroundColor(0xFF0C0C16);
        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setAllowFileAccess(false);
        // the free ngrok tunnel shows a warning page to anything that looks like a plain browser
        settings.setUserAgentString(settings.getUserAgentString() + " SkakaviKrompirApp");
        web.addJavascriptInterface(new Bridge(), "SkakaviNative");

        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                return bundled(request.getUrl());
            }

            // no @Override, so that it also compiles against SDKs older than 24
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri url = request.getUrl();
                if (HOST.equals(url.getHost())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, url));
                } catch (RuntimeException ignored) {
                    // no browser installed
                }
                return true;
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = callback;
                try {
                    startActivityForResult(params.createIntent(), PICK_FILE);
                } catch (RuntimeException e) {
                    fileCallback = null;
                    return false;
                }
                return true;
            }
        });

        setContentView(web);
        web.loadUrl("https://" + HOST + "/index.html");
    }

    /** The answer for a file that ships inside the APK; null lets the request go to the network. */
    private WebResourceResponse bundled(Uri url) {
        String host = url.getHost();
        String path = url.getPath() == null ? "" : url.getPath().replaceAll("/+", "/");
        String asset;
        if (HOST.equals(host)) {
            if (path.equals("/") || path.isEmpty()) path = "/index.html";
            asset = path.startsWith("/cdn/") ? path.substring(1) : "www" + path;
        } else if (CDN_HOST.equals(host) && path.startsWith("/archives/")) {
            // Pygbag asks for its package index by the full address
            asset = "cdn/" + path.substring("/archives/".length());
        } else {
            return null;
        }
        Map<String, String> headers = new HashMap<>();
        headers.put("Access-Control-Allow-Origin", "*");
        try {
            if (asset.contains("..")) throw new IOException("bad path");
            InputStream data = getAssets().open(asset);
            return new WebResourceResponse(mime(asset), null, 200, "OK", headers, data);
        } catch (IOException e) {
            return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", headers,
                    new ByteArrayInputStream(new byte[0]));
        }
    }

    private static String mime(String name) {
        if (name.endsWith(".html")) return "text/html";
        if (name.endsWith(".js")) return "text/javascript";
        if (name.endsWith(".wasm")) return "application/wasm";
        if (name.endsWith(".json")) return "application/json";
        if (name.endsWith(".css")) return "text/css";
        if (name.endsWith(".png")) return "image/png";
        if (name.endsWith(".ogg")) return "audio/ogg";
        return "application/octet-stream";
    }

    /** What the game can ask of the app (see game/cloud.py): keeping its data on the phone. */
    private class Bridge {
        private File file(String key) {
            StringBuilder name = new StringBuilder("save-");
            for (char c : key.toCharArray()) {
                if ((c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')) name.append(c);
                else name.append('_').append(Integer.toHexString(c));
            }
            return new File(getFilesDir(), name.append(".json").toString());
        }

        @JavascriptInterface
        public synchronized void save(String key, String data) {
            File target = file(key);
            File temp = new File(target.getPath() + ".tmp");
            try (FileOutputStream out = new FileOutputStream(temp)) {
                out.write(data.getBytes("UTF-8"));
                out.getFD().sync();
            } catch (IOException e) {
                return;
            }
            temp.renameTo(target);
        }

        @JavascriptInterface
        public synchronized String load(String key) {
            try (FileInputStream in = new FileInputStream(file(key))) {
                ByteArrayOutputStream out = new ByteArrayOutputStream();
                byte[] buffer = new byte[65536];
                for (int n = in.read(buffer); n > 0; n = in.read(buffer)) out.write(buffer, 0, n);
                return out.toString("UTF-8");
            } catch (IOException e) {
                return "";
            }
        }

        @JavascriptInterface
        public void minimize() {
            moveTaskToBack(true);
        }
    }

    @Override
    public void onBackPressed() {
        // the game's own "back" is Esc
        web.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_DOWN, KeyEvent.KEYCODE_ESCAPE));
        web.dispatchKeyEvent(new KeyEvent(KeyEvent.ACTION_UP, KeyEvent.KEYCODE_ESCAPE));
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == PICK_FILE && fileCallback != null) {
            fileCallback.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data));
            fileCallback = null;
        }
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) {
            getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                    | View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                    | View.SYSTEM_UI_FLAG_LAYOUT_STABLE | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
                    | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
            web.requestFocus();
        }
    }

    @Override
    protected void onPause() {
        web.onPause();
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }
}
