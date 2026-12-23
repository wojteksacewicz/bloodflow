var wrap=(name,data)=>[name,JSON.stringify(data),null,'generic']
var rpc=async(calls)=>{
  const r=await fetch('/_/Flow/data/batchexecute?rpcids='+calls.map(c=>c[0]).join(','),{method:'POST',headers:{'content-type':'application/x-www-form-urlencoded'},body:'f.req='+encodeURIComponent(JSON.stringify([calls.map(c=>wrap(...c))]))})
  return r.text()
}
var payload=text=>JSON.parse(JSON.parse(text.split('\n').find(l=>l.startsWith('[')))[0][2])
var $=id=>document.getElementById(id)
