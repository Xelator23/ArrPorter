# Parse upPollo text logs; never execute their contents.
# Output: start ISO timestamp TAB ready ISO timestamp TAB full source path.
# v1.22 identifies attempts with upload_id; legacy terminal messages have no ID,
# so overlapping legacy uploads remain ambiguous. Background screenshot tickets
# must all finish. CrowdNFO reads the client path and has no success log to await.

# Read logfmt fields without finding fake attributes inside a quoted message.
# Keep escapes verbatim: relevant escaped values are rejected, not guessed.
function parse_fields(line,    i,n,k,v,c,q,e,closed,ok) {
    for (k in field) delete field[k]
    for (k in escaped) delete escaped[k]
    for (k in quoted) delete quoted[k]
    for (k in record_ids) delete record_ids[k]
    i=1; n=length(line); ok=1
    while (i<=n) {
        while (i<=n && substr(line,i,1) ~ /[ \t]/) i++
        if (i>n) break
        k=""
        while (i<=n && substr(line,i,1) !~ /[= \t]/) k=k substr(line,i++,1)
        if (k !~ /^[A-Za-z_][A-Za-z0-9_.-]*$/ || substr(line,i,1)!="=") return 0
        i++; v=""; e=0; q=(substr(line,i,1)=="\"")
        if (q) {
            i++; closed=0
            while (i<=n) {
                c=substr(line,i++,1)
                if (c=="\"") { closed=1; break }
                if (c=="\\") {
                    if (i>n) return 0
                    e=1; c=c substr(line,i++,1)
                }
                v=v c
            }
            if (!closed || (i<=n && substr(line,i,1) !~ /[ \t]/)) return 0
        } else {
            while (i<=n && substr(line,i,1) !~ /[ \t]/) v=v substr(line,i++,1)
            if (v ~ /["\\]/) return 0
        }
        if (k=="upload_id") record_ids[v]=1
        if (k in field) ok=0
        else { field[k]=v; escaped[k]=e; quoted[k]=q }
    }
    # slog emits single-word messages without quotes, e.g. msg=Identified.
    return ok && ("time" in field) && ("msg" in field) && !escaped["time"]
}
function valid_id(id) { return length(id)==8 && id ~ /^[0-9a-fA-F]+$/ }
function identified_record() { return ("upload_id" in field) || ("endpoint" in field) }
function valid_context() {
    return valid_id(field["upload_id"]) && !escaped["upload_id"] &&
        field["endpoint"]=="/api/upload" && !escaped["endpoint"]
}
function block_active(    j) {
    for (j in running) if (running[j]) bad[j]=1
    if (legacy_current) bad[legacy_current]=1
    if (legacy_active) legacy_poisoned=1
}
function malformed_record(    id,j) {
    # A broken announcement must not become an apparent upload without tickets.
    block_active()
    for (id in record_ids) {
        if ((id in attempts) && attempts[id]>0) bad[attempts[id]]=1
        else attempts[id]=-1
    }
}
function context_job(    id) {
    id=field["upload_id"]
    if (!valid_context()) {
        if ((id in attempts) && attempts[id]>0) bad[attempts[id]]=1
        return 0
    }
    return (id in attempts) && attempts[id]>0 ? attempts[id] : 0
}
function announce(j,key) {
    if (key in owners) {
        if (owners[key]!=j) {
            if (owners[key]>0) bad[owners[key]]=1
            bad[j]=1; owners[key]=-1
        }
    } else { owners[key]=j; pending[j]++ }
}
function acknowledge(key,t,    owner) {
    if (!(key in owners)) { owners[key]=-1; return }
    owner=owners[key]
    if (owner>0 && !acknowledged[key]) {
        acknowledged[key]=1; pending[owner]--; ready[owner]=t
    }
}
function finish_identified(j,success) {
    if (ended[j]) {
        # A conflicting terminal result invalidates the entire attempt.
        if (!success || !succeeded[j]) bad[j]=1
        return
    }
    ended[j]=1
    if (running[j]) { running[j]=0; identified_active-- }
    if (success) { succeeded[j]=1; ready[j]=field["time"] }
    else bad[j]=1
}

/^time=/ {
    parsed=parse_fields($0)
    m=field["msg"]
    if (!parsed) {
        # A broken record may hide an announcement (including a missing opening
        # quote or a duplicate msg after a TAB). Never infer no background work
        # from a line whose fields cannot be read unambiguously.
        malformed_record()
        next
    }
    if (m ~ /^New Upload: /) {
        job++; starts[job]=field["time"]; paths[job]=substr(m,13)
        if (escaped["msg"] || paths[job] !~ /^\// || paths[job] ~ /[\\"\t\r]/) bad[job]=1
        if (identified_record()) {
            if (legacy_active) legacy_poisoned=1
            id=field["upload_id"]
            if (!valid_context()) {
                bad[job]=1
                if ((id in attempts) && attempts[id]>0) bad[attempts[id]]=1
                attempts[id]=-1
                next
            }
            if (id in attempts) {
                if (attempts[id]>0) bad[attempts[id]]=1
                bad[job]=1; attempts[id]=-1
                next
            }
            attempts[id]=job; running[job]=1; identified_active++
        } else {
            if (legacy_active || identified_active) legacy_poisoned=1
            legacy_active++; legacy_current=job
        }
        next
    }
    if (m=="upload started") {
        j=context_job()
        if (j && (ended[j] || (("path" in field) &&
            (escaped["path"] || field["path"]!=paths[j])))) bad[j]=1
        next
    }
    if (m ~ /^Screenshots .*follow in the background/) {
        if (identified_record()) {
            j=context_job()
            if (!j) { block_active(); next }
            if (!running[j]) { bad[j]=1; next }
            scope="id:" field["upload_id"] SUBSEP
        } else {
            # An unscoped announcement cannot be assigned among identified jobs.
            if (identified_active) block_active()
            j=legacy_current; scope="legacy" SUBSEP
            if (!j) { if (job) bad[job]=1; next }
            if (!legacy_active) { bad[j]=1; next }
        }
        if (escaped["msg"] || m ~ /[\\"\t\r]/ ||
            m !~ /^Screenshots for torrent [0-9]+ on .+ follow in the background, the result goes to the log$/) {
            bad[j]=1; next
        }
        key=m; sub(/^Screenshots for /,"",key)
        sub(/ follow in the background, the result goes to the log$/,"",key)
        announce(j,scope key)
        next
    }
    if (m ~ /^Screenshots added to /) {
        if (identified_record()) {
            j=context_job()
            if (!j) {
                if (valid_context() && !(field["upload_id"] in attempts)) attempts[field["upload_id"]]=-1
                next
            }
            if (("status" in field) && (escaped["status"] || field["status"]!="success")) { bad[j]=1; next }
            scope="id:" field["upload_id"] SUBSEP
        } else scope="legacy" SUBSEP
        if (escaped["msg"] || m ~ /[\\"\t\r]/ || m !~ /^Screenshots added to torrent [0-9]+ on .+$/) next
        key=m; sub(/^Screenshots added to /,"",key)
        acknowledge(scope key,field["time"])
        next
    }
    if (m=="upload finished") {
        j=context_job()
        if (j) finish_identified(j,field["outcome"]=="success" && !escaped["outcome"])
        else if (valid_context() && !(field["upload_id"] in attempts)) attempts[field["upload_id"]]=-1
        next
    }
    if (m=="Upload processed successfully") {
        # This uncorrelated legacy terminal must never approve an identified job.
        if (identified_record()) next
        if (legacy_active==1 && !legacy_poisoned && !identified_active) {
            succeeded[legacy_current]=1; ready[legacy_current]=field["time"]
        }
        if (legacy_active>0) legacy_active--
        if (!legacy_active) legacy_poisoned=0
        next
    }
    if (m ~ /^Error during upload processing:/) {
        if (identified_record()) {
            j=context_job(); if (j) finish_identified(j,0)
        } else {
            if (legacy_active>0) legacy_active--
            if (!legacy_active) legacy_poisoned=0
        }
    }
}
END {
    # Delay output so later upload-ID or legacy ticket reuse invalidates earlier
    # candidates too. Keep only attempt/ticket state, never complete log lines.
    for (i=1; i<=job; i++)
        if (succeeded[i] && !bad[i] && pending[i]==0)
            print starts[i] "\t" ready[i] "\t" paths[i]
}
