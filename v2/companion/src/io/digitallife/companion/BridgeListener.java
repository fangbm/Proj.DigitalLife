package io.digitallife.companion;

import android.service.notification.*;
import android.app.Notification;
import android.app.PendingIntent;
import android.app.ActivityOptions;
import android.os.SystemClock;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.*;
import org.json.*;

public class BridgeListener extends NotificationListenerService {
    private static volatile BridgeListener current;
    private ServerSocket server;
    private volatile boolean ready=false;
    private volatile long activeUntil=0;
    private final Set<String> packages=new HashSet<>();
    private final LinkedHashMap<String,JSONObject> queue=new LinkedHashMap<>();
    private final LinkedHashMap<String,PendingIntent> routes=new LinkedHashMap<>();
    private final Map<String,String> routeSources=new HashMap<>();
    private final Set<String> attemptedRoutes=new HashSet<>();
    private JSONObject publicShare;
    @Override public void onCreate() {
        super.onCreate();
        current=this;
        new Thread(() -> {
            try {
                server=new ServerSocket();server.bind(new InetSocketAddress("127.0.0.1",8766));
                while (!server.isClosed()) { try(Socket socket=server.accept()) { serve(socket); } catch(Exception ignored) {} }
            } catch(IOException ignored) {}
        },"digitallife-local-bridge").start();
    }
    @Override public void onListenerConnected() { ready=true; }
    @Override public synchronized void onListenerDisconnected() {ready=false;clear();}
    @Override public synchronized void onDestroy() { clear();try {if(server!=null)server.close();}catch(IOException ignored){} super.onDestroy(); }
    private void clear(){activeUntil=0;queue.clear();routes.clear();routeSources.clear();attemptedRoutes.clear();packages.clear();publicShare=null;BridgeIme.invalidate();AudioCaptureService.stopAll();SpeechAudio.stop();CalibrationActivity.stopAll();SpeechPlaybackService.stopAll();}
    public static void acceptPublicShare(String text,String subject,String referrer){
        BridgeListener s=current;if(s==null)return;
        synchronized(s){
            if(!s.active() || text==null || text.length()>6000)return;
            java.util.regex.Matcher m=java.util.regex.Pattern.compile("https://(?:b23\\.tv/[A-Za-z0-9]+|(?:www\\.|m\\.)?bilibili\\.com/video/BV[A-Za-z0-9]{10}/?)(?:\\?[^\\s<>\"，。]*)?").matcher(text);
            String url=null;while(m.find()){if(url!=null && !url.equals(m.group()))return;url=m.group();}
            if(url==null)return;
            try{s.publicShare=new JSONObject().put("receipt_id",java.util.UUID.randomUUID().toString())
                .put("url",url).put("subject",clip(subject,300)).put("referrer",clip(referrer,200))
                .put("received_elapsed",SystemClock.elapsedRealtime()).put("source","Android_ACTION_SEND_actual_share_intent");}
            catch(Exception ignored){}
        }
    }
    public static boolean sessionActive(){BridgeListener s=current;return s!=null && s.ready && SystemClock.elapsedRealtime()<s.activeUntil;}
    private boolean active(){if(SystemClock.elapsedRealtime()>=activeUntil){clear();return false;}return ready;}
    static String sha(String value) throws Exception {
        byte[] digest=MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8));
        StringBuilder out=new StringBuilder();for(byte b:digest)out.append(String.format("%02x",b));return out.toString();
    }
    static String clip(Object value,int max) {String s=value==null?"":value.toString();return s.substring(0,Math.min(max,s.length()));}
    private boolean trustedRouteCreator(String source,PendingIntent intent){
        if(intent==null)return false;
        String creator=intent.getCreatorPackage();
        if(source.equals(creator))return true;
        // Find X6 OEM push owns QQ's original notification PendingIntent.
        // Permit that fixed broker only when installed as a system app.
        if(!"com.tencent.mobileqq".equals(source) || !"com.heytap.mcs".equals(creator))return false;
        try{
            android.content.pm.ApplicationInfo info=getPackageManager().getApplicationInfo(creator,0);
            return info.uid==intent.getCreatorUid() && (info.flags&(android.content.pm.ApplicationInfo.FLAG_SYSTEM|android.content.pm.ApplicationInfo.FLAG_UPDATED_SYSTEM_APP))!=0;
        }catch(android.content.pm.PackageManager.NameNotFoundException missing){return false;}
    }
    private boolean routeAllowed(String key,PendingIntent intent){
        String source=routeSources.get(key);
        if(source==null)return false;
        return packages.contains(source) && trustedRouteCreator(source,intent);
    }
    @Override public synchronized void onNotificationPosted(StatusBarNotification sbn) {
        collect(sbn,"callback");
    }
    private void collect(StatusBarNotification sbn,String sourceKind) {
        if(!active() || !packages.contains(sbn.getPackageName()))return;
        if(!sbn.getUser().equals(android.os.Process.myUserHandle()))return;
        Notification n=sbn.getNotification();
        boolean call="call".equals(n.category) || "missed_call".equals(n.category);
        if((n.flags&Notification.FLAG_GROUP_SUMMARY)!=0)return;
        // Incoming calls can be ongoing notifications; keep their public metadata.
        if((n.flags&Notification.FLAG_ONGOING_EVENT)!=0 && !call)return;
        try {
            String title=clip(n.extras.getCharSequence(Notification.EXTRA_TITLE),100);
            CharSequence big=n.extras.getCharSequence(Notification.EXTRA_BIG_TEXT);
            String text=clip(big==null?n.extras.getCharSequence(Notification.EXTRA_TEXT):big,300);
            JSONArray actionTitles=new JSONArray();
            if(call && n.actions!=null)for(int i=0;i<Math.min(8,n.actions.length);i++)actionTitles.put(clip(n.actions[i].title,80));
            String key=sha(sbn.getKey()+"|"+sbn.getPostTime()+"|"+n.when+"|"+title+"|"+text
                +(call?"|"+n.category+"|"+actionTitles.toString():""));
            JSONObject event=new JSONObject().put("package",sbn.getPackageName()).put("event_key",key)
                .put("source_kind",sourceKind)
                .put("category",n.category==null?"":n.category)
                .put("ongoing",(n.flags&Notification.FLAG_ONGOING_EVENT)!=0)
                .put("action_titles",actionTitles)
                .put("content_intent_present",n.contentIntent!=null)
                .put("creator_matches_source",n.contentIntent!=null && sbn.getPackageName().equals(n.contentIntent.getCreatorPackage()))
                .put("route_creator_trusted",trustedRouteCreator(sbn.getPackageName(),n.contentIntent))
                .put("posted_at",sbn.getPostTime()/1000.0).put("age_seconds",Math.max(0,System.currentTimeMillis()-sbn.getPostTime())/1000.0)
                .put("_queued_elapsed",SystemClock.elapsedRealtime())
                .put("title",title).put("text",text);
            if(queue.size()>=100 && !queue.containsKey(key))queue.remove(queue.keySet().iterator().next());
            queue.put(key,event);
            if(trustedRouteCreator(sbn.getPackageName(),n.contentIntent)){
                if(routes.size()>=100 && !routes.containsKey(key)){String oldest=routes.keySet().iterator().next();routes.remove(oldest);routeSources.remove(oldest);}
                routes.put(key,n.contentIntent);
                routeSources.put(key,sbn.getPackageName());
            }
        }catch(Exception ignored){}
    }
    private void serve(Socket socket) throws Exception {
        socket.setSoTimeout(2000);
        InputStream in=socket.getInputStream();
        String first=line(in); if(first==null)return;
        String[] request=first.split(" ");if(request.length!=3)return;
        Map<String,String> headers=new HashMap<>();
        for(int i=0;i<32;i++){String h=line(in);if(h==null)return;if(h.isEmpty())break;int split=h.indexOf(':');if(split>0)headers.put(h.substring(0,split).toLowerCase(Locale.ROOT),h.substring(split+1).trim());}
        String token="";
        try{token=new String(Files.readAllBytes(new File(getFilesDir(),"bridge.token").toPath()),StandardCharsets.US_ASCII).trim();}catch(IOException ignored){}
        String auth=headers.getOrDefault("authorization","");
        if(!token.matches("[a-f0-9]{64}") || !MessageDigest.isEqual(("Bearer "+token).getBytes(StandardCharsets.US_ASCII),auth.getBytes(StandardCharsets.US_ASCII))){respond(socket,401,new JSONObject().put("error","unauthorized"));return;}
        int length=Integer.parseInt(headers.getOrDefault("content-length","0"));if(length<0 || length>("/speech/import".equals(request[1])?900000:16384))return;
        byte[] body=new byte[length];int read=0;while(read<length){int n=in.read(body,read,length-read);if(n<0)return;read+=n;}
        JSONObject data=length==0?new JSONObject():new JSONObject(new String(body,StandardCharsets.UTF_8));
        JSONObject response=new JSONObject();int status=200;
        // commitText runs on the main thread. Never wait for it while holding
        // this listener's monitor: incoming notification callbacks use it too.
        if("POST".equals(request[0]) && ("/input/text".equals(request[1]) || "/input/inspect".equals(request[1]))){
            boolean permitted;synchronized(this){permitted=active();}
            if(!permitted){respond(socket,409,new JSONObject().put("error","inactive"));return;}
            respond(socket,200,"/input/inspect".equals(request[1])?BridgeIme.inspect(data.getString("package"),data.getString("request_id")):BridgeIme.insert(data.getString("request_id"),data.getString("package"),data.getString("text")));return;
        }
        // Do not call into another app while holding the listener monitor.
        // Notification callbacks may arrive while the target starts.
        if("POST".equals(request[0]) && "/open_event".equals(request[1])){
            String key=data.getString("event_key");PendingIntent pendingRoute;long lease;
            synchronized(this){
                pendingRoute=routes.get(key);lease=activeUntil;
                if(!active() || !routeAllowed(key,pendingRoute)){
                    respond(socket,200,new JSONObject().put("dispatched",false).put("not_dispatched",true).put("reason","route_unavailable"));return;
                }
                if(!MainActivity.isForeground() || !attemptedRoutes.add(key)){
                    respond(socket,200,new JSONObject().put("dispatched",false).put("not_dispatched",true).put("reason","not_foreground_or_already_attempted"));return;
                }
            }
            if(!sessionActive() || activeUntil!=lease){respond(socket,200,new JSONObject().put("dispatched",false).put("not_dispatched",true).put("reason","lease_changed"));return;}
            try{
                ActivityOptions options=ActivityOptions.makeBasic();
                if(android.os.Build.VERSION.SDK_INT>=34)options.setPendingIntentBackgroundActivityStartMode(ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOWED);
                pendingRoute.send(this,0,null,null,null,null,options.toBundle());
                respond(socket,200,new JSONObject().put("dispatched",true).put("dispatch_evidence","PendingIntent_send_returned_not_UI_confirmation"));
            }catch(PendingIntent.CanceledException cancelled){
                respond(socket,200,new JSONObject().put("dispatched",false).put("not_dispatched",true).put("reason","route_cancelled"));
            }
            return;
        }
        synchronized(this){
            active();
            String route=request[0]+" "+request[1];
            switch(route){
            case "GET /share/latest":
                if(!active() || publicShare==null){response.put("available",false);}
                else{response=new JSONObject(publicShare.toString());response.put("available",true).put("age_seconds",(SystemClock.elapsedRealtime()-publicShare.getLong("received_elapsed"))/1000.0);response.remove("received_elapsed");}break;
            case "POST /share/ack":
                if(publicShare!=null && publicShare.getString("receipt_id").equals(data.getString("receipt_id")))publicShare=null;
                response.put("cleared",publicShare==null);break;
            case "GET /status":response.put("listener_ready",ready).put("active",activeUntil>0).put("queued",queue.size()).put("audio_authorized",AudioCaptureService.available()).put("ime_active",BridgeIme.available()).put("speech",SpeechAudio.status(false)).put("speech_playback_service",SpeechPlaybackService.status(this));break;
            case "POST /speech/init":if(!active()){status=409;response.put("error","inactive");}else response=SpeechAudio.initialize(this);break;
            case "POST /speech/synthesize":if(!active()){status=409;response.put("error","inactive");}else response=SpeechAudio.synthesize(this,data);break;
            case "POST /speech/status":if(!active()){status=409;response.put("error","inactive");}else response=SpeechAudio.status(data.optBoolean("fetch",false));break;
            case "POST /speech/play":if(!active()){status=409;response.put("error","inactive");}else response=SpeechAudio.play(data);break;
            case "POST /speech/import":if(!active()){status=409;response.put("error","inactive");}else response=SpeechAudio.importAsset(this,data);break;
            case "POST /speech/stop":SpeechAudio.stop();response.put("stopped",true);break;
            case "POST /speech/calibration":if(!active()){status=409;response.put("error","inactive");}else response=CalibrationActivity.result(data.optBoolean("fetch",false));break;
            case "POST /session":
                clear();int ttl=data.getInt("ttl_seconds");if(ttl<1||ttl>600)throw new IllegalArgumentException();
                JSONArray allowed=data.getJSONArray("packages");if(allowed.length()>20)throw new IllegalArgumentException();
                for(int i=0;i<allowed.length();i++){String p=allowed.getString(i);if(!p.matches("[A-Za-z_][A-Za-z0-9_]*(\\.[A-Za-z_][A-Za-z0-9_]*)+"))throw new IllegalArgumentException();packages.add(p);}
                activeUntil=SystemClock.elapsedRealtime()+ttl*1000L;
                // Session restarts may follow a human message by a few seconds.
                // Read only notifications still retained by Android, preserving
                // their actual post time, key, age, and package-owned route.
                try{StatusBarNotification[] retained=getActiveNotifications();if(retained!=null)for(StatusBarNotification n:retained)collect(n,"active_snapshot");}
                catch(SecurityException unavailable){response.put("snapshot_unavailable",true);}
                new android.os.Handler(getMainLooper()).postDelayed(() -> {synchronized(BridgeListener.this){if(SystemClock.elapsedRealtime()>=activeUntil)clear();}},ttl*1000L);
                response.put("active",ready).put("ttl_seconds",ttl);break;
            case "DELETE /session":clear();response.put("active",false);break;
            case "GET /events":JSONArray events=new JSONArray();if(active())for(JSONObject e:queue.values()){
                JSONObject copy=new JSONObject(e.toString());
                copy.put("age_seconds",e.getDouble("age_seconds")+(SystemClock.elapsedRealtime()-e.getLong("_queued_elapsed"))/1000.0);
                copy.remove("_queued_elapsed");events.put(copy);
            }response.put("events",events);break;
            case "POST /ack":JSONArray keys=data.getJSONArray("keys");for(int i=0;i<Math.min(100,keys.length());i++)queue.remove(keys.getString(i));response.put("remaining",queue.size());break;
            case "POST /test_notification":if(!active()){status=409;response.put("error","inactive");}else{MainActivity.postTest(this);response.put("posted",true);}break;
            case "POST /audio/start":if(!active()){status=409;response.put("error","inactive");}else{response=AudioCaptureService.startCapture(data.getString("package"),data.getInt("seconds"));}break;
            case "POST /audio/status":if(!active()){status=409;response.put("error","inactive");}else{response=AudioCaptureService.result(data.getString("capture_id"),false);}break;
            case "POST /audio/finish":if(!active()){status=409;response.put("error","inactive");}else{response=AudioCaptureService.result(data.getString("capture_id"),true);}break;
            case "POST /route_status":
                PendingIntent candidate=routes.get(data.getString("event_key"));
                response.put("available",active() && routeAllowed(data.getString("event_key"),candidate) && !attemptedRoutes.contains(data.getString("event_key")))
                    .put("requires_foreground",true).put("bridge_foreground",MainActivity.isForeground());break;
            default:status=404;response.put("error","not_found");
            }
        }
        respond(socket,status,response);
    }
    private String line(InputStream in)throws IOException{
        ByteArrayOutputStream bytes=new ByteArrayOutputStream();int c;
        while((c=in.read())!=-1){if(c=='\n')return new String(bytes.toByteArray(),StandardCharsets.US_ASCII).replace("\r","");bytes.write(c);if(bytes.size()>8192)throw new IOException();}return null;
    }
    private void respond(Socket socket,int status,JSONObject data)throws IOException{
        byte[] body=data.toString().getBytes(StandardCharsets.UTF_8);
        OutputStream out=socket.getOutputStream();out.write(("HTTP/1.1 "+status+" Result\r\nContent-Type: application/json\r\nContent-Length: "+body.length+"\r\nConnection: close\r\n\r\n").getBytes(StandardCharsets.US_ASCII));out.write(body);out.flush();
    }
}
