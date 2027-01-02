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
    if leader and leader == myhost:
     import logmsg
     logmsg.initlog(leaderip, myhost)
     logmsg.sendlog('Evacuaesu01','info',arg[0] if arg else 'system',hostn)

if __name__=='__main__':
 setall(*sys.argv[1:])
