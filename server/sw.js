// Only static UI is cached here. Private records belong to the authenticated session.
const cacheName="sova-ui-021b";
self.addEventListener("install",e=>e.waitUntil(caches.open(cacheName).then(c=>c.addAll(["/","/app.js","/style.css"]))));
self.addEventListener("activate",e=>e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith("sova-ui-")&&k!==cacheName).map(k=>caches.delete(k))))));
self.addEventListener("fetch",e=>{
 const u=new URL(e.request.url);if(e.request.method!=="GET"||u.origin!==location.origin||!["/","/app.js","/style.css"].includes(u.pathname))return;
 e.respondWith(fetch(e.request).catch(()=>caches.match(u.pathname)));
});
