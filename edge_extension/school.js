// Runs only in the top-level official course document. No script runs on a password form.
(() => {
  'use strict'
  if (location.origin!=='https://jwxk.jnu.edu.cn'||top!==self) return
  const root='/xsxkapp/sys/xsxkapp/'
  const select=(obj,fields)=>Object.fromEntries(fields.split(' ').filter(k=>Object.hasOwn(obj,k)).map(k=>[k,obj[k]]))
  const batchKeys='code name typeCode typeName beginTime endTime campus campusCode term termName semesterName isMajor canSelect displayFANKC displayXGXK displayTJKC displayTYKC displayALLKC'
  function studentView(row){
    const data=select(row,'code name campus campusName collegeName term termName semesterName isMajor')
    data.electiveBatchList=(row.electiveBatchList||[]).map(batch=>select(batch,batchKeys))
    return data
  }
  function clean(obj){
    if(Array.isArray(obj))return obj.map(clean)
    if(obj&&typeof obj==='object')return Object.fromEntries(Object.entries(obj)
      .filter(([k])=>!/(token|password|cookie|authorization|session|secret|ticket|phone|email|idcard|loginurl|^url$)/i.test(k))
      .map(([k,v])=>[k,clean(v)]))
    return typeof obj==='string'&&/(token|ticket|verifyID)=/i.test(obj)?'':obj
  }
  const categories=['programCourse.do','publicCourse.do','recommendedCourse.do']
  const results=['volunteerResult.do','publicCourseResult.do','courseResult.do']
  function spec(op,body,student){
    const get=(path,query)=>({path:path+'?'+new URLSearchParams(query),method:'GET'})
    const post=(path,form)=>({path,method:'POST',body:new URLSearchParams(form)})
    const id=String(student.code)
    if(op==='student')return get('student/'+id+'.do',{timestamp:Date.now()})
    const path='elective/'+op
    if(categories.includes(op)&&JSON.parse(body.querySetting)?.data?.studentCode===id)
      return post(path,{querySetting:body.querySetting})
    if(results.includes(op)&&body.studentCode===id)
      return get(path,select(body,'studentCode electiveBatchCode pageNumber pageSize timestamp'))
    if(op==='capacity'&&/^[\w-]+$/.test(body.teachingClassId))
      return get('elective/teachingclass/capacity.do',select(body,'teachingClassId capacitySuffix timestamp'))
    if(op==='studentstatus.do'&&body.studentCode===id)return post(path,{studentCode:id})
    if(op==='volunteer.do'){
      const form=JSON.parse(body.addParam)?.data
      if(form?.operationType==='1'&&form.studentCode===id&&String(form.campus)===String(student.campus)&&
        /^[a-zA-Z0-9_-]{1,64}$/.test(form.teachingClassId)&&['0','1'].includes(form.isMajor))
        return post(path,{addParam:body.addParam})
    }
    throw Error('unsupported operation')
  }
  async function run({op,body,account}){
    const student=JSON.parse(sessionStorage.getItem('studentInfo')||'null')
    if(!student?.code||!/^[A-Za-z0-9]{1,64}$/.test(student.code))return {error:'pending'}
    if(account&&String(student.code)!==account)return {error:'changed'}
    if(op!=='student'&&!account)return {error:'changed'}
    const {path,method,body:form}=spec(op,body,student)
    // The existing course site's application header is used only on this same origin.
    // No cookies, URL parameters or credentials are passed to the extension worker.
    const headers={'accept':'application/json','language':'zh_cn','x-requested-with':'XMLHttpRequest'}
    const siteHeader=sessionStorage.getItem('token')
    if(siteHeader)headers.token=siteHeader
    const response=await fetch('https://jwxk.jnu.edu.cn'+root+path,{
      method,body:form,headers,mode:'same-origin',credentials:'same-origin',
      redirect:'error',cache:'no-store',referrerPolicy:'origin',signal:AbortSignal.timeout(15000)
    })
    if(!response.ok)return {error:response.status===401?'login':'network'}
    const raw=await response.json()
    if(raw?.loginURL||!raw||typeof raw!=='object')return {error:'login'}
    if(op==='student'){
      if(String(raw.code)!=='1'||String(raw.data?.code)!==String(student.code)||!raw.data.campus||
         (student.campus&&String(raw.data.campus)!==String(student.campus)))return {error:'login'}
      return {data:clean(studentView(raw.data)),date:response.headers.get('date')}
    }
    if(['volunteer.do','studentstatus.do'].includes(op))return {data:clean(select(raw,'code msg'))}
    return {data:clean(raw)}
  }
  chrome.runtime.onMessage.addListener((message,sender,reply)=>{
    if(sender.id!==chrome.runtime.id||sender.tab||!message?.op)return false
    run(message).then(reply,()=>reply({error:'network'}))
    return true
  })
})()
