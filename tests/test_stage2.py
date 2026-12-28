"""Synthetic accounts and isolated journals. No real browser or enrolment."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import fusion
import stage2
from tests.test_fusion import fixture, result


class FollowUp(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError))
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.ledger=fusion.Ledger(self.root/'ledger.sqlite3')
        self.at=fusion.instant('2026-12-28 15:00:00')
        self.student,self.cat=fixture()
        self.first=self.cat['courses']['004']
        self.first.update(teacher='测试老师',exam_time='',test_class_id='',test_class_ids=[])
        self.cat['batches'][1].update(begin_time='2026-12-28 10:00:00',end_time='2026-12-31 10:00:00')
        self.plan=dict(plans=[dict(groups=[['001'],['004']])],active=0,registered=['004'],fixed=['001'])
        self.capacity=1
        self.observations=[]
        self.auth=SimpleNamespace(student_code='FICTITIOUS',campus='1',source='edge',offset=0,browser_request=self.bridge)
        self.loss=dict(state='missed',detail='明确落选',rows=[dict(result('001'),courseNumber='01')])
        self.selected=dict(state='selected',detail='已选',rows=[dict(result('004','S2'),courseNumber='03')])
        self.guard=True
        self.task=self.new()
        self.sender=self.enterContext(patch('fusion.send_one',return_value='accepted'))
        self.inspector=self.enterContext(patch('stage_results.inspect_results',return_value=self.loss))
        self.refresh=self.enterContext(patch('scanner.refresh_targets',side_effect=lambda *args:{'004':dict(self.first)}))
        await self.toggle(True)

    def new(self):
        return stage2.FollowUp(self.root/'stage2.json',self.ledger,now=lambda:self.at)

    def bridge(self,op,params,timeout):
        self.observations.append(op)
        if op=='volunteerResult.do':return dict(code='1',dataList=[])
        if op=='unsuccessful.do':return dict(code='1',dataList=[])
        if op=='publicCourseResult.do':
            return dict(code='1',dataList=[dict(result('004','V'),chooseVolunteer='1',courseNumber='03',teachingClassType='XGXK')])
        if op=='canchoose':
            return dict(code='1',canSelect='1',isMajor='1',teachingClassType='XGXK')
        if op=='capacity':
            return dict(code='1',data=dict(classCapacity=40,numberOfSelected=40-self.capacity))
        raise AssertionError(op)

    def later(self):
        self.at=stage2.OPEN+1
        self.first.update(batch_code='S2',batch_type='02',capacity=40,selected=39)
        self.cat['batches'][1].update(code='S2',type_code='02',begin_time=stage2.OPENS,end_time=stage2.ENDS)
        self.student['electiveBatchList'][1].update(code='S2',name='第二阶段退补改轮次',typeCode='02',
            displayXGXK='1',beginTime=stage2.OPENS,endTime=stage2.ENDS)
        self.plan={'fixed':['001']}

    async def toggle(self,on):
        st=self.task.status(self.auth,self.cat,self.plan)
        await self.task.toggle(dict(enabled=on,class_id='004',revision=st['revision']),self.auth,self.cat,self.plan)

    async def tick(self):
        await self.task.check(self.auth,self.student,self.cat,self.plan,lambda:self.guard)
        return self.task.status(self.auth,self.cat,self.plan)['phase']

    async def test_armed_no_calls_before_open_then_same_course_other_section(self):
        self.observations.clear()
        self.assertEqual(await self.tick(),'waiting')
        self.assertEqual(self.observations,[])
        self.later()
        self.task=self.new()
        self.inspector.return_value=dict(self.selected, rows=[dict(result('006','S2'),courseNumber='03')])
        self.assertEqual(await self.tick(),'selected')
        self.assertFalse(self.new().enabled)
        self.sender.assert_not_called()

    async def test_only_official_wish_is_independent_of_local_order(self):
        plan={**self.plan,'registeredRanks':{'004':'1'}}
        for groups in ([],[['001']],[['004','005']],[['005','004']]):
            plan['plans']=[dict(groups=groups)]
            candidate=stage2._candidate(self.auth,self.cat,plan)
            self.assertIsNotNone(candidate)
            self.assertEqual(candidate['class_id'],'004')
            self.assertEqual(plan['plans'][0]['groups'],groups)
        self.assertIsNone(stage2._candidate(self.auth,self.cat,dict(plan,registered=[])))
        self.assertIsNone(stage2._candidate(self.auth,self.cat,dict(plan,unresolved=['004'])))
        self.assertIsNone(stage2._candidate(self.auth,self.cat,dict(plan,fixed=['004'])))

    async def test_first_choice_never_decides_between_two_registered_wishes(self):
        self.cat['courses']['007']=dict(self.first,class_id='007',course_number='07')
        self.plan['registered']=['004','007']
        self.assertIsNone(stage2._candidate(self.auth,self.cat,self.plan))
        self.plan['registered']=['004']
        self.plan['fixed']=['007']
        self.cat['courses']['007']['course_number']=self.first['course_number']
        self.assertIsNone(stage2._candidate(self.auth,self.cat,self.plan))

    async def test_stopped_task_does_not_hide_a_new_official_wish(self):
        await self.toggle(False)
        self.plan['plans']=[dict(groups=[])]
        self.plan['registered']=[]
        self.assertIsNone(self.task.status(self.auth,self.cat,self.plan))
        self.cat['courses']['007']=dict(self.first,class_id='007',course_number='07')
        self.plan['registered']=['007']
        card=self.task.status(self.auth,self.cat,self.plan)
        self.assertEqual(card['class_id'],'007')
        self.assertFalse(card['enabled'])
        self.assertTrue(card['can_enable'])
        self.sender.assert_not_called()

    async def test_old_wish_does_not_imply_loss_unknown_never_writes(self):
        self.later()
        self.inspector.return_value=dict(state='unknown',detail='官网尚未公布',rows=[])
        self.assertEqual(await self.tick(),'blocked')
        self.sender.assert_not_called()

    async def test_watch_polls_only_capacity_between_full_checks(self):
        self.later()
        self.capacity=0
        for _ in range(30):
            self.assertEqual(await self.tick(),'watching')
            self.at+=1
        self.assertEqual(self.observations.count('capacity'),30)
        self.assertEqual(self.inspector.call_count,1)
        self.inspector.return_value=self.selected
        self.assertEqual(await self.tick(),'selected')
        self.assertEqual(self.observations.count('capacity'),30)
        self.sender.assert_not_called()

    async def test_release_rechecks_for_manual_success_immediately_before_sending(self):
        self.later()
        self.capacity=0
        self.assertEqual(await self.tick(),'watching')
        self.at+=1
        self.inspector.return_value=self.selected
        self.capacity=1
        self.assertEqual(await self.tick(),'selected')
        self.assertEqual(self.observations.count('capacity'),2)
        self.assertEqual(self.observations.count("canchoose"),1)
        self.sender.assert_not_called()

    async def test_probe_error_cools_down_until_new_full_check(self):
        self.later()
        self.capacity=0
        async def next_delay():
            return await self.task.check(self.auth,self.student,self.cat,self.plan,lambda:True)
        interval=await next_delay()
        self.assertIsNotNone(interval)
        self.assertAlmostEqual(interval,1,delta=.15)
        with patch('stage2._seats',side_effect=TimeoutError):
            self.assertGreaterEqual(await next_delay(),30)
        self.assertEqual(self.task.phase,'blocked')
        self.inspector.return_value=dict(state='unknown',detail='未公布',rows=[])
        self.assertGreaterEqual(await next_delay(),30)
        self.assertEqual(self.observations.count('capacity'),1)
        self.sender.assert_not_called()

    async def test_restarting_or_reconnecting_requires_a_fresh_result(self):
        self.later()
        self.capacity=0
        await self.tick()
        self.auth=SimpleNamespace(**vars(self.auth))
        await self.tick()
        self.assertEqual(self.inspector.call_count,2)
        self.task=self.new()
        self.inspector.return_value=self.selected
        self.assertEqual(await self.tick(),'selected')
        self.assertEqual(self.observations.count('capacity'),2)
        self.sender.assert_not_called()

    async def test_single_class_probe_does_not_busy_other_features(self):
        import asyncio
        lock=asyncio.Lock()
        self.later()
        self.capacity=0
        await self.tick()
        observed=[]
        def watch(*args):
            observed.append(lock.locked())
            return 1
        def inspect(*args,**kwargs):
            observed.append(lock.locked())
            return self.selected
        self.inspector.side_effect=inspect
        self.assertEqual(self.inspector.call_count,1)
        await self.tick()
        self.assertEqual(observed,[])
        with patch("stage2._seats",side_effect=watch):
            await self.task.check(self.auth,self.student,self.cat,self.plan,lambda:True,lock=lock)
        self.assertEqual(observed,[False,True])
        self.sender.assert_not_called()

    async def test_full_then_available_then_restart(self):
        self.later()
        self.capacity=0
        self.assertEqual(await self.tick(),'watching')
        self.sender.assert_not_called()
        self.capacity=1
        self.inspector.side_effect=[self.loss,self.selected]
        self.assertEqual(await self.tick(),'selected')
        self.assertEqual(self.sender.await_count,1)
        self.assertEqual(self.sender.call_args.args[2]['batch_code'],'S2')
        self.assertEqual(self.ledger.rows(fusion.owner('FICTITIOUS')),[])
        self.task=self.new()
        self.assertFalse(self.task.enabled)
        await self.tick()
        self.sender.assert_awaited_once()

    async def test_already_available_but_manual_selection_wins_race(self):
        self.later()
        self.inspector.side_effect=[self.loss,self.selected]
        self.assertEqual(await self.tick(),'selected')
        self.sender.assert_not_called()

    async def test_timeout_restart_read_only_then_confirm(self):
        self.later()
        self.sender.return_value='uncertain'
        self.assertEqual(await self.tick(),'pending')
        self.task=self.new()
        self.assertEqual(await self.tick(),'pending')
        self.inspector.return_value=self.selected
        self.assertEqual(await self.tick(),'selected')
        self.sender.assert_awaited_once()

    async def test_cancel_and_wrong_account(self):
        self.later()
        self.auth.student_code='OTHER'
        await self.task.check(self.auth,self.student,self.cat,self.plan,lambda:True)
        self.assertIsNone(self.task.status(self.auth,self.cat,self.plan))
        self.auth.student_code='FICTITIOUS'
        await self.toggle(False)
        self.assertFalse(self.new().enabled)
        await self.tick()
        self.sender.assert_not_called()

    async def test_invalid_round_and_deadline(self):
        self.later()
        self.student['electiveBatchList'][1]['name']='第一阶段专业课轮次'
        await self.tick()
        self.at=stage2.END
        self.assertEqual(await self.tick(),'expired')
        self.sender.assert_not_called()

    async def test_retained_professional_class_is_not_a_volunteer(self):
        self.later()
        c=self.cat['courses']['001']
        c['batch_code']='S2'
        target=self.task.target(self.auth)
        row=dict(result('001','R'),courseNumber=c['course_number'])
        self.assertTrue(stage2.retained_class(self.cat,row,'S2',target))
        for bad in (dict(row,courseNumber='BAD'),dict(row,chooseVolunteer='1'),
                    dict(row,electiveBatchCode='V'),dict(row,testTeachingClassId='LAB')):
            self.assertFalse(stage2.retained_class(self.cat,bad,'S2',target))

    async def test_cancel_during_slow_result_read(self):
        self.later()
        def cancel(*args,**kwargs):
            self.guard=False
            return self.loss
        self.inspector.side_effect=cancel
        await self.tick()
        self.sender.assert_not_called()
        self.assertEqual(self.ledger.rows(fusion.owner('FICTITIOUS')),[])

    async def test_eligibility_conflict_and_session_cancellation(self):
        self.later()
        for key,val in [('is_conflict',True),('teacher','另一位'),('can_select','0'),('time_place','1-16周 星期一 第3节-第4节')]:
            self.refresh.side_effect=None
            self.refresh.return_value={'004':{**self.first,key:val}}
            await self.tick()
        self.refresh.return_value={'004':self.first}
        self.guard=False
        await self.tick()
        self.sender.assert_not_called()

    async def test_explicit_full_no_blind_replay(self):
        self.later()
        self.sender.return_value='full'
        self.assertEqual(await self.tick(),'watching')
        self.task=self.new()
        await self.tick()
        self.sender.assert_awaited_once()
