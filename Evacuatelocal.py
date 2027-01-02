#!/usr/bin/python3
import subprocess,sys, datetime
from etcddel import etcddel as deli 
from etcdput import etcdput as put 


def setall(hostn,*arg):

 cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py clusternode'
 myhost=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
 print('hihihih')
 cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py clusternodeip'
 myip=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
 cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py ActivePartners/'+hostn
 hostip=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
 cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py leader'
 leader=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
 cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py leaderip'
 leaderip=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
 if myhost in hostn:
  put(leaderip, 'configured/'+hostn,'reset')
  put(myip, 'configured/'+hostn,'reset')
  put(leaderip, 'rebootme/'+hostn,'pls_fromevacuate')
  cmdline=['/TopStor/docker_setup.sh','reset']
  #result=subprocess.run(cmdline,stdout=subprocess.PIPE)
 elif leader and leader == myhost and not __import__('os').environ.get('QC_EVAC_BG'):
    # test 2982 QX-396 step 1 (F-070e): on the leader this clean-up ran inside the checksyncs pass (removetargetdisks,
    # hostlost, the 60 s repeat delete of F-070b, the log row): the pass, and every other sync request and the isinsync
    # check behind it, waited minutes (isinsync 'no' after 272 s). The leader runs it detached (this file again, with
    # QC_EVAC_BG=1) and the pass goes on at once.
    import os
    env = dict(os.environ, QC_EVAC_BG='1')
    subprocess.Popen([sys.executable, '/pace/Evacuatelocal.py', hostn] + list(arg), env=env, cwd='/pace',
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    with open('/root/evacuatelocal.log','a') as f:
     f.write(datetime.datetime.now().strftime('%m/%d/%Y %H:%M:%S')+' '+hostn+' clean-up started in the background\n')
 else:
    cmdline=['/pace/removetargetdisks.sh', hostn, hostip]
    result=subprocess.run(cmdline,stdout=subprocess.PIPE)
    cmdline=['/pace/hostlost.sh',leader, leaderip, myhost, myip, hostn]
    result=subprocess.run(cmdline,stdout=subprocess.PIPE)
    # QC-FIX F-017 (test 687 QX-088 step 2): the leader's etcd answers only on the cluster address, not on
    # clusternodeip, so deli(myip,...) on the leader deleted nothing and alias/, cversion/, configured/... of the
    # evacuated host stayed. Use leaderip on the leader, as hostlost.sh does.
    etcdip = leaderip if (leader and leader == myhost and leaderip) else myip
    deli(etcdip,"",hostn)
    # test 2979 QX-382 step 1 (F-070): the evacuation ended without its success row: only Evacuatebyleader.setall (never
    # called) sent Evacuaesu01. The leader logs it here once the host's keys are gone (arg[0] = the requesting user).
    # F-070b (same step, re-run): the clean-up can run while the evacuated node is still going down; its last sync pass
    # then writes its acknowledgements (sync/*/initial/request/<host>) again after the delete (75 keys were left). The
    # leader deletes again for one minute, and every stage is traced in /root/evacuatelocal.log.
    if leader and leader == myhost:
     import time, traceback
     def trace(msg):
      with open('/root/evacuatelocal.log','a') as f:
       f.write(time.strftime('%m/%d/%Y %H:%M:%S')+' '+hostn+' '+msg+'\n')
     trace('deleted keys on '+etcdip)
     for _ in range(6):
      time.sleep(10)
      deli(etcdip,"",hostn)
     trace('deleted again for 60 s')
     # F-070c: pace/logmsg.py is an old copy that only sends the row (the notification key got it, no row was written);
     # the row goes through /TopStor/logmsg.py (stores log/<id> first, then sends), as heartbeat.py does for Partst02
     try:
      r = subprocess.run(['docker','exec','etcdclient','/TopStor/logmsg.py','Evacuaesu01','info',arg[0] if arg else 'system',hostn],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
      trace('Evacuaesu01 sent rc='+str(r.returncode)+' '+r.stdout.decode('utf-8','replace')[-200:].replace('\n',' '))
     except Exception:
      trace('Evacuaesu01 failed: '+traceback.format_exc().replace('\n',' | ')[-400:])

if __name__=='__main__':
 setall(*sys.argv[1:])
