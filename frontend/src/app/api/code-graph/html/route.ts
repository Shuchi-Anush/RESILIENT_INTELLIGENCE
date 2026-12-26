import { NextRequest, NextResponse } from 'next/server';
import { BridgeHttpError, readCodeGraphHtmlArtifact } from '@/lib/code-graph/graphifyBridge';

export const dynamic = 'force-dynamic';

function injectExploreEmbedBridge(
  html: string,
  theme: 'light' | 'dark',
  renderer: 'native-offline' | 'offline',
): string {
  const styleTag =
    '<style id="ri-embed-style">#sidebar{display:none!important;}#graph{width:100%!important;flex:1 1 100%!important;}#info-content,.field,.field b,#sidebar{overflow-wrap:anywhere!important;word-break:break-word!important;}#legend,.legend-item,#toolbar,button,input,select{font-size:12px!important;}button:focus-visible,input:focus-visible,a:focus-visible,select:focus-visible,[tabindex]:focus-visible{outline:2px solid #2563eb!important;outline-offset:2px!important;}.ri-sr-only{position:absolute!important;width:1px!important;height:1px!important;padding:0!important;margin:-1px!important;overflow:hidden!important;clip:rect(0,0,0,0)!important;white-space:nowrap!important;border:0!important;}</style>';
  const bridgeScript = `<script id="ri-embed-bridge">
(function(){
  var RENDERER=${JSON.stringify(renderer)};
  var readyPosted=false;
  function postToParent(payload){
    try{if(window.parent&&window.parent!==window)window.parent.postMessage(payload,'*');}catch(_){}
  }
  function emitReady(){
    if(readyPosted)return;
    readyPosted=true;
    postToParent({type:'ri-graph-ready',renderer:RENDERER});
  }
  function isSafeLabel(v){
    return typeof v==='string'&&v.trim().length>0&&v.length<=512&&!/[\\r\\n\\0]/.test(v);
  }
  function setTheme(t){
    var btn=document.querySelector('[data-theme-choice="'+t+'"]');
    if(btn)btn.click();
  }
  function enhanceA11y(){
    try{
      if(!document.querySelector('h1')){
        var h=document.createElement('h1');
        h.className='ri-sr-only';
        h.textContent='Interactive Code Graph';
        document.body.insertBefore(h,document.body.firstChild);
      }
      var g=document.getElementById('graph');
      if(g&&!document.querySelector('main')){
        g.setAttribute('role','main');
        g.setAttribute('aria-label','Code graph canvas');
      }
      var search=document.getElementById('search');
      if(search&&!search.getAttribute('aria-label')&&!search.id.match(/^$/)){
        search.setAttribute('aria-label','Search graph nodes');
      }
      var regionMap=[['toolbar','Graph toolbar'],['legend','Community legend'],['controls','Graph controls'],['info','Node details']];
      for(var r=0;r<regionMap.length;r++){
        var el=document.getElementById(regionMap[r][0]);
        if(el&&!el.getAttribute('role')&&!el.closest('main,aside,nav,header,footer')){
          el.setAttribute('role','region');
          el.setAttribute('aria-label',regionMap[r][1]);
        }
      }
      var cbs=document.querySelectorAll('.legend-cb, input[type="checkbox"]');
      for(var i=0;i<cbs.length;i++){
        var cb=cbs[i];
        if(cb.getAttribute('aria-label')||cb.getAttribute('aria-labelledby'))continue;
        var hasLabel=cb.id&&document.querySelector('label[for="'+cb.id.replace(/"/g,'')+'"]');
        if(hasLabel)continue;
        var parent=cb.closest('label,.legend-item,li,div');
        var raw=parent?(parent.textContent||'').replace(/\\s+/g,' ').trim():'';
        cb.setAttribute('aria-label',raw?'Toggle '+raw:'Toggle community '+(i+1));
      }
      var orphanChildren=document.body.children;
      for(var j=0;j<orphanChildren.length;j++){
        var child=orphanChildren[j];
        var tag=child.tagName?child.tagName.toLowerCase():'';
        if(tag==='script'||tag==='style'||tag==='h1'||tag==='main'||tag==='aside'||tag==='nav'||tag==='header'||tag==='footer')continue;
        if(child.getAttribute('role'))continue;
        if(child.id==='sidebar')child.setAttribute('role','complementary');
        else if(child.textContent&&child.textContent.trim().length>0){
          child.setAttribute('role','region');
          child.setAttribute('aria-label',child.id?child.id.replace(/[-_]+/g,' '):'Graph panel');
        }
      }
    }catch(_){}
  }
  window.addEventListener('DOMContentLoaded',function(){
    enhanceA11y();
    setTimeout(enhanceA11y,400);
    setTheme(${JSON.stringify(theme)});
    var lb=document.getElementById('labels-btn');
    if(lb&&lb.getAttribute('aria-pressed')==='true'){lb.click();}
    if(typeof network!=='undefined'&&network&&typeof network.once==='function'){
      if(network.physics&&network.physics.options&&network.physics.options.enabled===false){
        emitReady();
      }else{
        network.once('stabilizationIterationsDone',emitReady);
        setTimeout(emitReady,15000);
      }
    }else{
      emitReady();
    }
    var box=document.getElementById('info-content');
    if(box&&window.MutationObserver){
      var obs=new MutationObserver(function(){
        var bold=box.querySelector('.field b');
        if(bold&&bold.textContent&&isSafeLabel(bold.textContent)){
          postToParent({type:'ri-graph-select',label:bold.textContent.trim()});
          return;
        }
        var text=(box.textContent||'').trim();
        var m=/Node:\\s*([^\\n]+)/.exec(text);
        if(m&&m[1]&&isSafeLabel(m[1])){
          postToParent({type:'ri-graph-select',label:m[1].trim()});
        }
      });
      obs.observe(box,{childList:true,subtree:true});
    }
  });
  window.addEventListener('message',function(ev){
    if(!ev||ev.source!==window.parent)return;
    var d=ev.data;
    if(!d||typeof d!=='object')return;
    if(d.type==='ri-graph-theme'&&(d.theme==='light'||d.theme==='dark')){
      setTheme(d.theme);
    }else if(d.type==='ri-focus-node'&&isSafeLabel(d.label)){
      var target=d.label.trim();
      var inp=document.getElementById('search');
      if(!inp)return;
      inp.value=target;
      inp.dispatchEvent(new Event('input',{bubbles:true}));
      setTimeout(function(){
        var items=document.querySelectorAll('#search-results .search-item');
        var exact=null;
        for(var i=0;i<items.length;i++){
          if((items[i].textContent||'').trim()===target){exact=items[i];break;}
        }
        var chosen=exact||items[0];
        if(chosen)chosen.click();
      },120);
    }
  });
})();
</script>`;
  const headIdx = html.toLowerCase().lastIndexOf('</head>');
  let out =
    headIdx >= 0 ? html.slice(0, headIdx) + styleTag + html.slice(headIdx) : html;
  const bodyIdx = out.toLowerCase().lastIndexOf('</body>');
  out =
    bodyIdx >= 0
      ? out.slice(0, bodyIdx) + bridgeScript + out.slice(bodyIdx)
      : `${out}${bridgeScript}`;
  return out;
}

export async function GET(req: NextRequest): Promise<NextResponse> {
  const rawRenderer = req.nextUrl.searchParams.get('renderer');
  const renderer: 'native-offline' | 'offline' | 'vis' =
    rawRenderer === 'vis' ? 'vis' : rawRenderer === 'native-offline' ? 'native-offline' : 'offline';
  const embed = req.nextUrl.searchParams.get('embed') === 'ri';
  const download = req.nextUrl.searchParams.get('download') === '1';
  const theme = req.nextUrl.searchParams.get('theme') === 'dark' ? 'dark' : 'light';
  try {
    const { html: rawHtml, isOfflineSelfContained } = await readCodeGraphHtmlArtifact(renderer);
    const html =
      embed && !download && isOfflineSelfContained && (renderer === 'offline' || renderer === 'native-offline')
        ? injectExploreEmbedBridge(rawHtml, theme, renderer)
        : rawHtml;

    // Strict CSP: both offline Canvas and inlined native vis-network@9.1.6 run with
    // connect-src 'none' and zero external scripts inside sandbox="allow-scripts".
    const csp = isOfflineSelfContained
      ? "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
      : "default-src 'none'; script-src 'unsafe-inline' https://unpkg.com/vis-network@9.1.6/; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'";

    const headers: Record<string, string> = {
      'content-type': 'text/html; charset=utf-8',
      'content-security-policy': csp,
      'x-content-type-options': 'nosniff',
      'x-frame-options': 'SAMEORIGIN',
      'referrer-policy': 'no-referrer',
      'cache-control': 'no-store',
    };
    if (download) {
      const filename =
        renderer === 'native-offline'
          ? 'graph-offline.html'
          : renderer === 'offline'
            ? 'offline-canvas.html'
            : 'graph.html';
      headers['content-disposition'] = `attachment; filename="${filename}"`;
    }

    return new NextResponse(html, {
      status: 200,
      headers,
    });
  } catch (err) {
    if (err instanceof BridgeHttpError) {
      return NextResponse.json(
        { detail: { code: err.code ?? 'code_graph_error', message: err.message } },
        { status: err.status },
      );
    }
    return NextResponse.json(
      { detail: { code: 'code_graph_error', message: err instanceof Error ? err.message : String(err) } },
      { status: 500 },
    );
  }
}
