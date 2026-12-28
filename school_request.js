// One call in the dedicated school document. Only filtered application results leave the page.
async args => {
  'use strict'
  if (location.origin!=='https://jwxk.jnu.edu.cn'||top!==self||document.querySelector('input[type=password]')) return {error:'pending'}
  const root='/xsxkapp/sys/xsxkapp/'
  const select=(obj,fields)=>Object.fromEntries(fields.split(' ').filter(k=>Object.hasOwn(obj,k)).map(k=>[k,obj[k]]))
  const batchKeys='code name typeCode typeName beginTime endTime campus campusCode term termName semesterName isMajor canSelect displayFANKC displayXGXK displayTJKC displayTYKC displayALLKC'
  function studentView(row){
    const data=select(row,'code name campus campusName collegeName term termName semesterName isMajor')
    data.electiveBatchList=(row.electiveBatchList||[]).map(batch=>select(batch,batchKeys))
    if(row.electiveBatch?.code) data.electiveBatch=select(row.electiveBatch,'code name typeCode')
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
  // The school "检查" panel returns separate findings for different menus.
  // A successful GET alone is not permission. Do not return the student's reason list.
  function eligibility(raw,body,account,campus){
    const d=raw?.data, unknown={data:{code:'1',canSelect:''}}
    const scalar = v => typeof v==='string'||Number.isSafeInteger(v)
    if(!scalar(raw?.code)||String(raw.code)!=='1')return {data:{code:'0',canSelect:''}}
    if(!d||![d.studentCode,d.campus,d.electiveBatchCode,d.isMajor].every(scalar)||
       typeof d.teachingClassType!=='string'||
       String(d.studentCode)!==account||String(d.campus)!==campus||
       String(d.electiveBatchCode)!==body.electiveBatchCode||!Array.isArray(d.reasonList)||
       !['0','1'].includes(String(d.isMajor))) return unknown
    const reasons=d.reasonList.map(x=>typeof x==='string'?x.replace(/\s+/g,'').replace(/：/g,':').replace(/，/g,','):'')
    const ids=reasons.filter(t=>t.startsWith('学生:'))
    if(ids.length!==1||ids[0]!=='学生:'+account+',教学班:'+body.teachingClassId)return unknown
    const labels={
      XGXK:['通识教育选修课','通识选修课','通选课'], TJKC:['推荐班课程','推荐课程'],
      FANKC:['方案内课程','培养方案内课程'], QXKC:['全校课程'], TYKC:['体育课','体育课程']
    }
    const kind=d.teachingClassType
    if(!Object.hasOwn(labels,kind))return unknown
    const entries=reasons.filter(r=>labels[kind].some(l=>r.startsWith(l+':')))
      .map(r=>r.slice(r.indexOf(':')+1).replace(/[。！!]+$/,''))
    if(entries.length!==1)return unknown
    const verdict=entries[0]==='可以选课'?'1':/(不能选课|不可以选课|不允许选课|不可选课)/.test(entries[0])?'0':''
    return {data:{code:'1',isMajor:String(d.isMajor),teachingClassType:kind,canSelect:verdict}}
  }
  function spec(op,body,student){
    const get=(path,query)=>({path:path+'?'+new URLSearchParams(query),method:'GET'})
    const post=(path,form)=>({path,method:'POST',body:new URLSearchParams(form)})
    const id=String(student.code)
    if(op==='student')return get('student/'+id+'.do',{timestamp:Date.now()})
    if(op==='canchoose'&&typeof body.teachingClassId==='string'&&/^[\w-]{1,64}$/.test(body.teachingClassId)&&
        typeof body.electiveBatchCode==='string'&&/^[\w-]{1,100}$/.test(body.electiveBatchCode))
      return get('util/canchoose.do',{xh:id,jxbid:body.teachingClassId,xklcdm:body.electiveBatchCode,timestamp:Date.now()})
    const path='elective/'+op
    if(categories.includes(op)&&JSON.parse(body.querySetting)?.data?.studentCode===id)
      return post(path,{querySetting:body.querySetting})
    if(results.includes(op)&&body.studentCode===id)
      return get(path,select(body,'studentCode electiveBatchCode pageNumber pageSize timestamp'))
    // Only read the two history views. Never call the separate acknowledgement endpoint.
    if(op==='unsuccessful.do'&&body.studentCode===id&&['0','1'].includes(body.isRead)&&
        typeof body.electiveBatchCode==='string'&&/^[\w-]{1,100}$/.test(body.electiveBatchCode)&&
        student.electiveBatch?.code===body.electiveBatchCode)
      return get(path,select(body,'studentCode electiveBatchCode isRead'))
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
  async function run({op,body,account,campus}){
    const student=JSON.parse(sessionStorage.getItem('studentInfo')||'null')
    if(!student?.code||!/^[A-Za-z0-9]{1,64}$/.test(student.code))return {error:'pending'}
    if(account&&(String(student.code)!==account||String(student.campus)!==campus))return {error:'changed'}
    if(op!=='student'&&!account)return {error:'changed'}
    const {path,method,body:form}=spec(op,body,student)
    // The existing course site's application header is used only on this same origin.
    // Only structured, filtered results are returned to the workbench.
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
    if(op==='canchoose')return eligibility(raw,body,account,campus)
    if(op==='student'){
      if(String(raw.code)!=='1'||String(raw.data?.code)!==String(student.code)||!raw.data.campus||
         (student.campus&&String(raw.data.campus)!==String(student.campus)))return {error:'login'}
      return {data:clean(studentView(raw.data)),date:response.headers.get('date')}
    }
    if(['volunteer.do','studentstatus.do'].includes(op))return {data:clean(select(raw,'code msg'))}
    return {data:clean(raw)}
  }
  try { return await run(args) } catch { return {error:'network'} }
}
