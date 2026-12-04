# Parse the supplied upPollo text log format, never execute its contents.
# Output: start ISO timestamp TAB ready ISO timestamp TAB full source path.
# Overlapping uploads are never accepted: terminal messages have no job ID.
# Resume only after every observed start has a terminal success/error message.
# Newer upPollo can keep reading the source for background screenshots after
# core completion. Wait for every announced torrent/tracker ticket. CrowdNFO
# reads the placed client path and has no separate success log to wait for.
function timestamp(line, t) {
    t=line; sub(/^time=/,"",t); sub(/ .*/,"",t)
    return t
}
function message(line, m) {
    m=line; sub(/^.* msg="/,"",m); sub(/"$/,"",m)
    return m
}
/^time=.* msg="New Upload: / {
    if (active) poisoned=1
    active++
    job++
    starts[job]=timestamp($0)
    path=$0; sub(/^.* msg="New Upload: /,"",path)
    if (path !~ /"$/) { poisoned=1; next }
    sub(/"$/,"",path)
    # Reject escaped paths rather than guessing how the logger encodes them.
    if (path ~ /[\\"\t\r]/ || path !~ /^\//) poisoned=1
    paths[job]=path
    next
}
/^time=.* msg="Screenshots .*follow in the background/ {
    if (!job) next
    m=message($0)
    # Missing torrent IDs and changed/escaped messages must not fall through
    # to the legacy case without background work.
    if (!active || m ~ /[\\"\t\r]/ || $0 !~ /"$/ ||
        m !~ /^Screenshots for torrent [0-9]+ on .+ follow in the background, the result goes to the log$/) {
        bad[job]=1
        next
    }
    key=m
    sub(/^Screenshots for /,"",key)
    sub(/ follow in the background, the result goes to the log$/,"",key)
    # A reused ticket cannot identify which upload a later success belongs to.
    if (key in owners) {
        if (owners[key] != job) {
            if (owners[key] > 0) bad[owners[key]]=1
            bad[job]=1
            owners[key]=-1
        }
    } else {
        owners[key]=job
        pending[job]++
    }
    next
}
/^time=.* msg="Screenshots added to torrent [0-9]+ on .*"$/ {
    key=message($0)
    sub(/^Screenshots added to /,"",key)
    if (key ~ /[\\"\t\r]/) next
    if (!(key in owners)) {
        # An earlier/orphan success cannot confirm a later announcement.
        owners[key]=-1
        next
    }
    owner=owners[key]
    if (owner > 0 && !acknowledged[key]) {
        acknowledged[key]=1
        pending[owner]--
        ready[owner]=timestamp($0)
    }
    next
}
/^time=.* msg="Upload processed successfully"$/ {
    if (active == 1 && !poisoned) {
        succeeded[job]=1
        ready[job]=timestamp($0)
    }
    if (active > 0) active--
    if (!active) poisoned=0
    next
}
END {
    # Delay output so later ticket reuse can invalidate an earlier candidate.
    for (i=1; i<=job; i++)
        if (succeeded[i] && !bad[i] && pending[i] == 0)
            print starts[i] "\t" ready[i] "\t" paths[i]
}
/^time=.* msg="Error during upload processing:/ {
    if (active > 0) active--
    if (!active) poisoned=0
    next
}
