"""Entirely fictitious layout data. The server will never let this enter the live engine."""
def catalog():
    entries = [
        ('101','A01','工程热力学','林老师','一',3,4,3,36,36),
        ('102','A01','工程热力学','何老师','四',3,4,3,22,36),
        ('103','A01','工程热力学','许老师','三',8,9,3,28,36),
        ('201','A02','数据分析基础','宋老师','二',6,8,3,23,40),
        ('202','A02','数据分析基础','黎老师','一',6,8,3,19,40),
        ('301','A03','工程设计实践','吴老师','三',3,5,2,25,35),
        ('302','A03','工程设计实践','梁老师','五',6,8,2,21,35),
        ('401','A04','城市与建筑','周老师','四',6,7,2,60,80),
        ('402','A04','城市与建筑','罗老师','五',3,4,2,69,80),
        ('501','A05','科技写作','苏老师','二',3,4,2,22,32),
        ('601','A06','新能源技术','王老师','一',3,4,2,29,45),
        ('701','A07','摄影与光影','叶老师','五',1,2,2,17,30),
    ]
    courses={}
    for i,(cid,code,name,teacher,day,first,last,credit,selected,cap) in enumerate(entries):
        bt='01' if code in ('A04','A07') else '02'
        courses[cid]=dict(class_id=cid,course_number=code,course_name=name,teacher=teacher,
            time_place=f'1-16周 星期{day} 第{first}节-第{last}节 教学楼{201+i}',
            exam_time='无考试',credit=str(credit),capacity=cap,selected=selected,
            batch_code='DEMO'+bt,batch_name='示例批次',batch_type=bt,campus='DEMO',
            teaching_class_type='XGXK' if bt=='01' else 'FANKC',department='示例学院',
            nature='示例课程',is_full=selected>=cap,is_conflict=False,can_select='1',has_test=False)
    return dict(demo=True,updated_at='离线示例',courses=courses,
        reference=['101','102','201','202','301','401','501'],
        student={'campus_name':'示例校区'},batches=[
        dict(code='DEMO'+bt,type_code=bt,name='示例批次',begin_time='2026-01-01 10:00:00',
            end_time='2026-01-01 12:00:00') for bt in ('02','01')])
