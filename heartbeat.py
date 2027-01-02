#!/usr/bin/python3

import sys, os, subprocess
from etcdget import etcdget as get
from etcdput import etcdput as put 
from etcddel import etcddel as dels 
from time import sleep
from time import time as stamp

leader, leaderip, myhost, myhostip, nextleader, nextleaderip = '','','','','',''
etcd = ''
dev = 'enp0s8'
os.environ['ETCDCTL_API']= '3'


def dosync(*args):
  global etcd, leader ,leaderip, myhost, myhostip, nextleader, nextleaderip
  put(leaderip, *args)
  put(leaderip, args[0]+'/'+leader,args[1])
  return 




def splitnext(value):
 # nextlead/er is '<host>/<ip>', written by the leader (see leadernextlead).  Older branches wrote the bare
 # host name; a value without a host in it ('None', '_1', '-1') means there is no next leader.
 value = str(value)
 if 'dhcp' not in value:
  return '', ''
 parts = value.split('/')
 return parts[0], (parts[1] if len(parts) > 1 else '')

def getnextlead():
 # read only: a node never announces itself, the leader names the next leader and syncs it to every node
 global etcd, leader ,leaderip, myhost, myhostip, nextleader, nextleaderip
 nextleader, nextleaderip = splitnext(get(etcd,'nextlead/er')[0])
 if nextleader and not nextleaderip:
  nextleaderip = str(get(etcd,'ready/'+nextleader)[0])
 return nextleader , nextleaderip

readyseen = None

# QSD5.337 (test 646 QX-047 step 3): a peer is declared lost only after HOLDOFF seconds of failed checks in a row (it took ~3-4 s:
# the leader's bond0 re-activations of one NFS address change, ~6 s, made the follower take over while the leader kept running,
# both nodes leader and the pool imported on both). For the leader its own node address (ready/<leader>) is checked as well as
# the cluster address: a leader that answers on its node address is not lost. failsince: peer (or '__localetcd__') -> first
# failure of the current run of failures.
HOLDOFF = 7   # test 680: rounds on a dead peer take ~2.5 s now: lost on the ~4th failed round (~7.5 s), still more than the ~6 s bond blip of test 646
# QSD5.393 (test 615 QX-016, split brain): under load (load ~15 on 2 vCPU, a 1.2 GB SMB write filling a home) a run of
# failures lasted HOLDOFF seconds after one or two slow rounds.  A run now has to last HOLDOFF seconds AND MINROUNDS failed
# rounds, and before a peer is declared lost a second, cheap signal is asked (tcpalive: a TCP connect to its etcd or ssh port;
# a powered-off node answers neither, a busy one answers both from its kernel).
MINROUNDS = 3
failsince = dict()
failrounds = dict()
# test 683: an nmap started at boot (bond0 still coming up) hung in poll() for over an hour; check_output had no timeout,
# so the heartbeat loop never ran a round and the follower never took over when the leader stopped.  Every nmap/ping
# call has a timeout now (check_output kills the child when it expires).
NMAPSECS = 10

def reachable(ip):
 # nmap on the etcd port (host discovery as root) and, if that does not say up, one ping
 if not ip:
  return False
 try:
  res = subprocess.check_output(['nmap','--max-rtt-timeout','500ms','-n','-p','2379',ip],stderr=subprocess.STDOUT,timeout=15).decode('utf-8')
  if 'Host is up' in res or 'open' in res:
   return True
 except Exception:
  pass
 try:
  subprocess.check_output(['ping','-c','1','-w','1',ip],stderr=subprocess.STDOUT,timeout=5)
  return True
 except Exception:
  return False

def tcpalive(*ips):
 # QSD5.393: True when any of <ips> accepts a TCP connection on the etcd (2379) or ssh (22) port within 3 s.  No child
 # process is started (a fork of nmap/ping is what gets slow on a loaded node); the peer's kernel answers the SYN even
 # when its user space is starved, and a node that is off or cut from the network answers nothing.
 # QC-FIX F-015 (test 680 step 2): the connects run in parallel with a 1 s timeout (one after another, 3 s each, a dead
 # leader with two addresses cost ~7 s before the take-over began); a busy kernel answers a SYN on the LAN in ms
 import socket, threading
 found = []
 def one(ip, port):
  try:
   with socket.create_connection((str(ip), port), timeout=1):
    found.append(1)
  except Exception:
   pass
 threads = [ threading.Thread(target=one, args=(ip, port), daemon=True) for ip in ips
             if ip and ip not in ('_1', '-1', 'None') for port in (2379, 22) ]
 for t in threads:
  t.start()
 for t in threads:
  t.join(2)
 return len(found) > 0

def probepeer(hostip, port, nodeip=''):
 # QC-FIX F-015 (test 680 step 2): one round on a peer: nmap on its address, one ping, and (for the leader) its node
 # address, all at the same time. One after another (nmap, ping, then nmap + ping of the node address) a round on a dead
 # leader took 5-6 s, and the 3 rounds of MINROUNDS ~12 s more. Returns (state, nmap output): ok, ok on node address, lost.
 import threading
 out = {'res': ''}
 def nm():
  try:
   out['res'] = subprocess.check_output(['nmap','--max-rtt-timeout','500ms','--host-timeout','1500ms','-n','-p',port,hostip],
                                        stderr=subprocess.STDOUT,timeout=NMAPSECS).decode('utf-8')
  except Exception:
   pass
 def pg():
  try:
   subprocess.check_output(['ping','-c','1','-w','1',hostip],stderr=subprocess.STDOUT,timeout=5)
   out['ping'] = True
  except Exception:
   pass
 def nd():
  try:
   subprocess.check_output(['ping','-c','1','-w','1',nodeip],stderr=subprocess.STDOUT,timeout=5)
   out['node'] = True
  except Exception:
   if tcpalive(nodeip):
    out['node'] = True
 jobs = [nm, pg] + ([nd] if nodeip else [])
 threads = [ threading.Thread(target=j, daemon=True) for j in jobs ]
 for t in threads:
  t.start()
 for t in threads:
  t.join(NMAPSECS + 1)
 if 'Host is up' in out['res'] or 'open' in out['res'] or out.get('ping'):
  return 'ok', out['res']
 if out.get('node'):
  return 'ok on node address', out['res']
 return 'lost', out['res']

def heldoff(key, failed, what, since=None):
 # True while a run of failures of <key> is shorter than HOLDOFF seconds or MINROUNDS rounds (the caller does not act
 # yet); an ok check ends the run
 if not failed:
  failsince.pop(key, None)
  failrounds.pop(key, None)
  return False
 # QC-FIX F-015: the run starts when the first failed round started (it was stamped at its end, ~a round late)
 first = failsince.setdefault(key, since if since else stamp())
 failrounds[key] = failrounds.get(key, 0) + 1
 if stamp() - first < HOLDOFF or failrounds[key] < MINROUNDS:
  print(what, 'failing for', int(stamp() - first), 's,', failrounds[key], 'rounds, lost only after', HOLDOFF, 's and', MINROUNDS, 'rounds')
  return True
 failsince.pop(key, None)
 failrounds.pop(key, None)
 with open('/root/heartproblem','a') as f:
  f.write(chr(10)+what+' failed for '+str(int(stamp() - first))+' s in a row'+chr(10))
 return False

def leadernextlead(knowns):
 # LEADER ONLY.  The leader names the next leader: a node that has just become ready, or -- when the
 # current one is not a ready node any more (lost, evacuated, this node itself after a take over, None) --
 # another ready node.  It writes nextlead/er = '<host>/<ip>' and posts the sync request (the request and
 # the leader's own done mark), so the checksyncs looper of every node copies it into its local etcd.
 global etcd, leader ,leaderip, myhost, myhostip, readyseen
 others = [ (k[0].split('/')[1], str(k[1])) for k in knowns if 'ready/' in str(k[0]) and k[0].split('/')[1] != myhost ]
 names = [ o[0] for o in others ]
 new = [] if readyseen is None else [ o for o in others if o[0] not in readyseen ]
 readyseen = set(names)
 if len(others) == 0:
  return
 current = str(get(leaderip,'nextlead/er')[0])
 curhost, curip = splitnext(current)
 if len(new) > 0:
  choice = new[-1]
 elif curhost not in names:
  choice = others[-1]
 else:
  choice = [ o for o in others if o[0] == curhost ][0]
 value = choice[0]+'/'+choice[1]
 if current == value:
  return
 print('next leader is now', value, 'it was', current)
 put(leaderip, 'nextlead/er', value)
 dels(leaderip,'sync/nextlead/Add_er','--prefix')
 dosync('sync/nextlead/Add_er_'+choice[0]+'::'+choice[1]+'/request','nextlead_'+str(stamp()))

# test 3041 QX-521 (F-106): FOLLOWER ONLY. The leader writes nextlead/er and syncs it once; a follower's copy that went
# wrong or missing (a return left '_1', a lost key) was never corrected, and at the next leader stop this follower found
# no next leader. Every NLCHECK seconds the follower compares its own copy with the leader's and, when the leader's value
# names a host and differs, writes it to its OWN etcd (never to the leader's) and logs one line.
NLCHECK = 10
nlchecked = 0
def followernextlead():
 global etcd, leader, leaderip, myhost, myhostip, nextleader, nextleaderip, nlchecked
 if stamp() - nlchecked < NLCHECK or not myhost or myhost == leader or not myhostip:
  return
 nlchecked = stamp()
 try:
  leadval = str(get(leaderip, 'nextlead/er')[0])
  mine = str(get(myhostip, 'nextlead/er')[0])
 except Exception as e:
  print('nextlead check failed', e)
  return
 if 'dhcp' not in leadval or mine == leadval:
  return
 put(myhostip, 'nextlead/er', leadval)
 nextleader, nextleaderip = splitnext(leadval)
 with open('/root/heartproblem','a') as f:
  f.write('\nnextlead/er repaired from the leader: '+mine+' -> '+leadval+' '+str(stamp())+'\n')

def hostlost(host, hostip):
                global etcd, leader ,leaderip, myhost, myhostip, nextleader, nextleaderip
                # QSD5.393 (test 615 QX-016): the leader once ran this for ITSELF (its own etcd did not answer for 61 s under
                # load): hostlost.sh deleted its own disks (the pool's local leg), the pool, ready/ and hosts/ keys of its own
                # host, so the member saw an owner-less pool and imported it while this node still had it (split brain).
                # A node is never lost to itself.
                if host == myhost:
                        print('hostlost refused for this node itself', host)
                        with open('/root/heartproblem','a') as f:
                                f.write('\nhostlost refused for this node itself: '+str(host)+' '+str(hostip)+' '+str(stamp())+'\n')
                        return
                with open('/root/heartproblem','a') as f:
                        f.write('nmap:\n'+host+' '+hostip)

                stampit = str(stamp())
                port = myport = '2379'
                # from this node's own etcd: asking the lost leader's etcd only waited 2 s for the timeout and returned nothing
                clusterip = get(etcd,'namespace/mgmtip')[0]
                if host == leader:
                    dels(myhostip, 'pools',host)
                    dels(myhostip, 'vol',host)
                    print('leader lost. nextleader is ',nextleader, 'while my host',myhost)
                    nextleader, nextleaderip =  splitnext(get(etcd,'nextlead/er')[0])
                    if nextleader:
                        if not nextleaderip:
                            nextleaderip = myhostip if nextleader == myhost else str(get(etcd,'ready/'+nextleader)[0])
                        leader = nextleader 
                        put(myhostip,'leader',leader)
                    if myhost == nextleader:
                        cmdline='/pace/leaderlost.sh '+leader+' '+leaderip+' '+myhost+' '+myhostip+' '+nextleader+' '+nextleaderip+' '+clusterip+' '+host
                        result=subprocess.check_output(cmdline.split(),stderr=subprocess.STDOUT).decode('utf-8')
                        etcd = leaderip
                        dels(leaderip, 'sync/hostdown/'+host,'--prefix')
                        put(leaderip,'sync/hostdown/'+host+'_/request','hostdown_'+stampit)
                        put(leaderip,'sync/hostdown/'+host+'_/request/'+myhost,'hostdown_'+stampit)
                    put(etcd,'refreshdisown/'+myhost,'yes')
                    result='failed'
                    # wait for the cluster ip to answer again, but never for ever: after 5 minutes give up
                    # and go back to the main loop (it used to spin here, without a pause, until a restart)
                    waituntil = stamp() + 300
                    while 'ok' not in str(result):
                        if stamp() > waituntil:
                            print('no leader answers on', leaderip, 'after 5 minutes .... back to the main loop')
                            with open('/root/heartproblem','a') as f:
                                f.write('\nno new leader on '+leaderip+' after 300s\n')
                            break
                        sleep(1)
                        print('chceking new leader')
                        cmdline='nmap --max-rtt-timeout 500ms -n -p '+port+' '+leaderip 
                        try:
                            result=subprocess.check_output(cmdline.split(),stderr=subprocess.STDOUT,timeout=NMAPSECS).decode('utf-8')
                        except Exception:
                            result=''
                        if 'Host is up' in result or 'open' in result:
                            result = (host,'ok')
                        else:
                            result = (host,'lost')
                
                else:
                    dels(leaderip, 'pools',host)
                    # QX-006 step 7: a lost member made no bell or log event at all (only the lost-leader path, leaderlost.sh,
                    # sends Partst02).  The leader now sends the same "Node : <host> is down" warning, once per loss (the
                    # host leaves ready/ just below, so this branch does not run again for it).
                    if myhost == leader:
                        try:
                            subprocess.run(['docker','exec','etcdclient','/TopStor/logmsg.py','Partst02','warning','system',host],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
                        except Exception:
                            pass
                dels(etcd, 'cpuperf/'+host)
                cmdline='/pace/hostlost.sh '+leader+' '+leaderip+' '+myhost+' '+myhostip+' '+host
                result=subprocess.check_output(cmdline.split(),stderr=subprocess.STDOUT).decode('utf-8')
                dels(etcd,'ready/',host)
                dels(etcd, 'running/', host)
                dels(etcd, 'host', host)
                dels(etcd, 'known/',host)
                dels(etcd, 'vol',host)
                dels(etcd, 'sync/hostdown',host)


def hostfound(host, hostip):
                """Recovery path: a peer that was previously hostlost() is reachable again.
                Re-publish the four membership keys that hostlost() deletes, and trigger
                the peer's own republish path so its disk/pool records come back too."""
                global etcd, leader ,leaderip, myhost, myhostip
                with open('/root/heartproblem','a') as f:
                        f.write('recovery:\n'+host+' '+hostip+'\n')
                put(etcd, 'ready/'+host, hostip)
                put(etcd, 'known/'+host, hostip)
                put(etcd, 'running/'+host, hostip)
                put(etcd, 'host/'+host, hostip)
                # no /pace/hostfound.sh exists (never did): the returning node's own docker_setup.sh republishes its ready/ key and syncs it
def heartbeat(*args):
    global etcd, leader ,leaderip, myhost, myhostip
    cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py leader'
    leader=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
    cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py leaderip'
    leaderip=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
    cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py clusternode'
    myhost=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
    cmdline='docker exec etcdclient /TopStor/etcdgetlocal.py clusternodeip'
    myhostip=subprocess.run(cmdline.split(),stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
    nochange = 1
    knownsn =  0
    # QC-FIX F-033 (test 707 QX-108 step 3): a node that came back sent no event at all (Partsu01 "completed joining"
    # existed only in msgsglobal.txt). The leader remembers the ready/ hosts of its last good read; a host that is
    # ready again (after hostlost deleted its key, or a first join) gets one info event. None at the first read.
    seenready = None
    port = myport = '2379'
    if myhost == leader:
        etcd = leaderip
    else:
        etcd = myhostip
    nextleader, nextleaderip = getnextlead()
    while True:
        print('looping')
        sleep(1)
        tries = 0
        while tries < 8:
            knowns = get(etcd, 'ready','--prefix')
            if 'dhcp' in str(knowns):
                tries = 10
                break
            tries +=1
        if len(knowns) == knownsn and knownsn == 1:
            print('only one host is running..,,will do nothing')
            continue
        knownsn = len(knowns)
        if heldoff('__localetcd__', tries < 10, 'ready keys from the local etcd '+str(etcd)):
           continue
        if tries < 10 and myhost == leader:
           # QSD5.393: the leader's own etcd is slow or down: that is no lost leader (it is this node); wait for it
           print('the local etcd does not answer on this leader, nothing is declared lost')
           # QC-FIX F-005 (test 664 QX-065 step 2): after a take-over the new leader's etcd can answer but hold no ready/
           # key at all (its copy never had them); zpooltoimport then finds "ready list not readable" and never imports
           # the pool. When this node is still the leader and its etcd answers, its own ready/<host> is written again.
           try:
              nowleader = subprocess.run(['docker','exec','etcdclient','/TopStor/etcdgetlocal.py','leader'],
                                         stdout=subprocess.PIPE).stdout.decode('utf-8').replace('\n','').replace(' ','')
              # both names must be known: on a node still starting both are '' and '' == '' wrote a key 'ready/'
              # without a host (seen at node1's return), which nextlead then picked as '/<ip>'
              if myhost.startswith('dhcp') and nowleader == myhost and leader == myhost and myhostip \
                 and 'dhcp' in str(get(etcd, 'ActivePartners', '--prefix')):
                 put(etcd, 'ready/'+myhost, myhostip)
                 with open('/root/heartproblem','a') as f:
                    f.write('\nleader '+myhost+' had no ready/ keys: ready/'+myhost+' written again '+str(stamp())+'\n')
           except Exception as e:
              print('ready key re-assert failed', e)
           continue
        if tries < 10 and (tcpalive(leaderip) or reachable(leaderip)):
           # QSD5.393: this follower's etcd does not answer, but the leader does: the leader is not lost
           print('the local etcd does not answer, the leader', leader, leaderip, 'does: not lost')
           with open('/root/heartproblem','a') as f:
              f.write('\nlocal etcd '+str(etcd)+' unreadable, leader '+str(leader)+' '+str(leaderip)+' alive: not lost '+str(stamp())+'\n')
           continue
        if tries < 10:
           hostlost(leader, leaderip)
        elif myhost == leader:
           leadernextlead(knowns)
        else:
           followernextlead()
        if tries >= 10:
           try:
              nowready = {str(k[0]).split('/',1)[1]: str(k[1]) for k in knowns
                          if isinstance(k, (tuple, list)) and len(k) > 1 and str(k[0]).startswith('ready/dhcp')}
              if seenready is not None and myhost == leader:
                 for rhost, rip in nowready.items():
                    if rhost != myhost and rhost not in seenready:
                       subprocess.run(['docker','exec','etcdclient','/TopStor/logmsg.py','Partsu01','info','system',rhost,rip],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
                       with open('/root/heartproblem','a') as f:
                          f.write('\nnode '+rhost+' '+rip+' is ready again: Partsu01 sent '+str(stamp())+'\n')
              seenready = nowready
           except Exception as e:
              print('node-up event failed', e)

        # Recovery: ActivePartners that are NOT in knowns were hostlost'd earlier.
        # Nmap them and re-publish membership keys if they're reachable again.
        try:
            partners = get(etcd, 'ActivePartners', '--prefix')
            known_hosts = set(known[0].split('/')[1] for known in knowns)
            for partner in partners:
                phost = partner[0].split('/')[1]
                pip = partner[1]
                if phost == '':
                    # QC-FIX F-008: a key 'ActivePartners/' without a host (written by a setup run that had no host
                    # name) is no partner; hostfound('') wrote the key 'ready/' again on every loop
                    continue
                if phost == myhost or phost in known_hosts:
                    continue
                cmdline='nmap --max-rtt-timeout 500ms -n -p '+port+' '+pip
                res=subprocess.check_output(cmdline.split(),stderr=subprocess.STDOUT,timeout=NMAPSECS).decode('utf-8')
                if 'Host is up' in res or 'open' in res:
                    hostfound(phost, pip)
        except Exception:
            pass
        for known in knowns:
            host = known[0].split('/')[1]
            if host == myhost:
                continue
            if host == leader:
                hostip = leaderip
            else:
                hostip = known[1]
            print('nmapping')
            # QC-FIX F-015 (test 680 step 2): nmap, ping and the leader's node address in parallel (see probepeer)
            roundstart = stamp()
            nodeip = str(known[1]) if host == leader and str(known[1]) not in ('', leaderip) else ''
            state, res = probepeer(hostip, port, nodeip)
            result = (host, state)
            print(result)
            if state == 'ok on node address':
                print('leader',host,'does not answer on',leaderip,'but on its node address',known[1],': not lost')
            if heldoff(host, 'ok' not in str(result), 'host '+host+' '+hostip, roundstart):
                continue
            if 'ok' not in str(result) and tcpalive(hostip, str(known[1])):
                # QSD5.393: nmap and ping failed for HOLDOFF s and MINROUNDS rounds, but the peer's kernel accepts a TCP
                # connection: it is alive (busy), never lost
                print('host', host, 'failed nmap/ping but answers TCP: not lost')
                with open('/root/heartproblem','a') as f:
                        f.write('\nhost '+host+' '+hostip+' failed nmap/ping but answers TCP: not lost '+str(stamp())+'\n')
                continue
            if 'ok' not in str(result):
                with open('/root/heartproblem','a') as f:
                        f.write('OK:\n'+host+' '+res)
                hostlost(host, hostip)
                break
    print(leader ,leaderip, myhost, myhostip)
    return leader ,leaderip, myhost, myhostip

 


if __name__=='__main__':

 print(leader ,leaderip, myhost, myhostip)
 heartbeat(*sys.argv)
