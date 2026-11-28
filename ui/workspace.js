window.addEventListener("DOMContentLoaded",()=>{
  for(const button of document.querySelectorAll(".sova-space")){
    button.onclick=()=>{
      let base=Services.prefs.getStringPref("sova.workspace.url","");
      if(!base || window.event?.shiftKey)base=window.prompt("Адрес рабочего сервера Sova (HTTPS)",base);
      if(!base)return;
      try{
        const url=new URL(base);
        if(url.username || url.password || !(url.protocol==="https:" || (url.protocol==="http:" && ["localhost","127.0.0.1"].includes(url.hostname))))throw Error();
        Services.prefs.setStringPref("sova.workspace.url",url.origin);
        document.getElementById("tabmail").openTab("contentTab",{url:url.origin+"/#"+button.dataset.page});
      }catch{window.alert("Введи HTTPS-адрес сервера или http://localhost для локального запуска.");}
    };
  }
},{once:true});
