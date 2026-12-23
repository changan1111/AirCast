-- AirCast for mpv (build 1.1)
-- Mark one or more In/Out ranges in mpv and send them to AirCast as pieces.
-- Copy this file to mpv's  scripts  folder and aircast.conf to its  script-opts  folder (see docs/MPV_IN_OUT.md).
-- Needs mpv 0.35 or newer and curl (included with Windows 10+ and macOS).
--
--   i = set In        o = set Out        a = add In/Out as a piece (clears the marks for the next one)
--   d = delete last piece    Ctrl+l = list pieces    Ctrl+s = send ALL pieces of this file to AirCast
--   Ctrl+x = clear everything here
--
-- What is sent: the file path, the frame rate mpv reports, and for each piece the time of the first included frame (In) and the
-- time of the LAST included frame (Out), in seconds from the FIRST VIDEO FRAME of the file. AirCast turns times into frame numbers.
-- Marks are only taken on a PAUSED picture, so they are frame-exact. Nothing is ever written to the video file.

local mp      = require 'mp'
local utils   = require 'mp.utils'
local msg     = require 'mp.msg'
local options = require 'mp.options'

local VERSION = "1.1"

local o = {
    server = "",                        -- AirCast address with its port, no trailing slash (set in aircast.conf)
    token = "",                         -- your personal token (AirCast: user menu > My mpv token)
    nas_root = "",                      -- where the NAS recordings folder is on THIS PC: \\NAS-NAME\INGEST\BASEBAND_INGEST  or  /Volumes/INGEST/BASEBAND_INGEST
    path_map = "",                      -- optional: PC_PREFIX=SERVER_PREFIX, several separated by ;   (normally empty)
    curl = "curl",                      -- name or full path of curl
    curl_extra_args = "",               -- only for https with your own certificate authority, for example:  --cacert C:\path\root.crt
    timeout = 15,                       -- seconds to wait for AirCast
    require_pause = true,               -- marks are only taken on a paused picture (frame-exact). Keep it yes.
    osd_seconds = 3,
    list_seconds = 8,
    key_in = "i",
    key_out = "o",
    key_add = "a",
    key_delete = "d",
    key_list = "Ctrl+l",
    key_send = "Ctrl+s",
    key_clear = "Ctrl+x",
    probe = false,                      -- used by tools/mpv_frame_check.py only
    probe_steps = 0,
}
options.read_options(o, "aircast")

local MAX_PIECES = 50
local store = {}            -- per file: { marks_in, marks_out, pieces = { {in_time, out_time} ... }, sent }

-- ---------------------------------------------------------------------------------------------- small helpers
local function say(text, seconds)
    mp.osd_message(text, seconds or o.osd_seconds)
    msg.info((text:gsub("\n", " | ")))
end

local function is_windows_path(p)
    return p:match("^%a:[/\\]") ~= nil or p:match("^[/\\][/\\]") ~= nil
end

local function slashes(p)
    return (p:gsub("\\", "/"))
end

local function esc_json(s)
    return (s:gsub('[%c"\\]', function(c)
        if c == '"' then return '\\"' elseif c == "\\" then return "\\\\" end
        return string.format("\\u%04x", c:byte())
    end))
end

local function esc_curl(s)        -- a value inside "..." of a curl config file
    return (s:gsub('[\\"]', function(c) return "\\" .. c end))
end

local function current_path()
    local p = mp.get_property("path")
    if not p or p == "" then return nil end
    if p:match("^%a[%w+.-]*://") then return nil end          -- a web address, not a file
    if not (is_windows_path(p) or p:sub(1, 1) == "/") then      -- relative: make it absolute
        local wd = mp.get_property("working-directory") or ""
        p = utils.join_path(wd, p)
    end
    return p
end

local function state()
    local p = current_path()
    if not p then return nil, nil end
    if not store[p] then store[p] = { pieces = {}, sent = false } end
    return store[p], p
end

-- ---------------------------------------------------------------------------------------------- frame rate + timecode (display only)
-- AirCast decides the frame numbers. The numbers here are only for what is shown on the screen.
local function rational_fps()
    local f = mp.get_property_number("container-fps")
    if not f or f <= 0 then f = mp.get_property_number("estimated-vf-fps") end
    if not f or f <= 0 then f = mp.get_property_number("video-params/fps") end
    if not f or f <= 0 then return nil end
    for _, k in ipairs({ { 24000, 1001 }, { 30000, 1001 }, { 60000, 1001 }, { 120000, 1001 } }) do
        if math.abs(f - k[1] / k[2]) < 0.01 then return k[1], k[2], f end
    end
    return math.floor(f + 0.5), 1, f
end

local function nearest_frame(t)        -- the same rule as the server: the nearest frame, counted from the first frame
    local num, den = rational_fps()
    if not num then return nil end
    return math.floor(t * num / den + 0.5)
end

local function tc_parse(tc)
    if not tc then return nil end
    local h, m, s, sep, f = tc:match("^(%d+):(%d+):(%d+)([:;.,])(%d+)$")
    if not h then return nil end
    return tonumber(h), tonumber(m), tonumber(s), tonumber(f), sep == ";"
end

local function tc_to_frames(h, m, s, f, drop, nom)
    if drop then
        local d = math.floor(nom / 15)
        local tm = 60 * h + m
        return (h * 3600 + m * 60 + s) * nom + f - d * (tm - math.floor(tm / 10))
    end
    return (h * 3600 + m * 60 + s) * nom + f
end

local function frames_to_tc(n, nom, drop)
    if drop then
        local d = math.floor(nom / 15)
        local per10 = nom * 600 - d * 9
        local permin = nom * 60 - d
        local big, rem = math.floor(n / per10), n % per10
        n = n + d * 9 * big + ((rem >= d) and d * math.floor((rem - d) / permin) or 0)
    end
    local f = n % nom
    local s = math.floor(n / nom) % 60
    local m = math.floor(n / (nom * 60)) % 60
    local h = math.floor(n / (nom * 3600)) % 24
    return string.format("%02d:%02d:%02d%s%02d", h, m, s, drop and ";" or ":", f)
end

-- "11:00:08:05" when the file carries a start timecode (the same numbers AirCast shows), else "00:00:08.200 (frame 205)"
local function show_pos(t)
    local num, den = rational_fps()
    local n = nearest_frame(t)
    local md = mp.get_property_native("metadata") or {}
    local h, m, s, f, drop = tc_parse(md.timecode or md.Timecode or md.TIMECODE)
    if num and n and h then
        local nom = math.floor(num / den + 0.5)
        return frames_to_tc(tc_to_frames(h, m, s, f, drop, nom) + n, nom, drop)
    end
    return string.format("%02d:%02d:%06.3f%s", math.floor(t / 3600), math.floor(t / 60) % 60, t % 60, n and (" (frame " .. n .. ")") or "")
end

local function length_text(a, b)          -- "7 s 15 f": the first and the last frame are both included
    local num, den = rational_fps()
    local na, nb = nearest_frame(a), nearest_frame(b)
    if not (num and na and nb) then return "?" end
    local n = nb - na + 1
    local nom = math.floor(num / den + 0.5)
    return string.format("%d s %d f", math.floor(n / nom), n % nom)
end

local function frames_text(n)
    local num, den = rational_fps()
    local nom = num and math.floor(num / den + 0.5) or 25
    return string.format("%d s %d f", math.floor(n / nom), n % nom)
end

-- ---------------------------------------------------------------------------------------------- the time origin of the file
-- mpv's time 0 is not always the first picture (a file whose timestamps start late, audio that starts before the video).
-- AirCast counts frames from the first video frame, so once per file the script asks mpv where that frame is and subtracts it.
local origin, probe_state, resume, resume_pause = nil, "idle", nil, false

local function rel_time()
    local t = mp.get_property_number("time-pos")
    if not t or not origin then return nil end
    return t - origin
end

local function snapshot_probe()
    local num, den, f = rational_fps()
    local t = mp.get_property_number("time-pos")
    io.stdout:write("PROBE " .. string.format('{"t_rel":%.9f,"time_pos":%.9f,"origin":%.9f,"fps":%s,"est_frame":%s}',
        (t or 0) - (origin or 0), t or 0, origin or 0, f and string.format("%.9f", f) or "null",
        tostring(mp.get_property_number("estimated-frame-number") or "null")) .. "\n")
    io.stdout:flush()
    mp.command("quit")
end

local function probe_steps(n)
    if n == 0 then return snapshot_probe() end
    local before = mp.get_property_number("time-pos")
    mp.commandv(n > 0 and "frame-step" or "frame-back-step")
    local waited, timer = 0, nil
    timer = mp.add_periodic_timer(0.02, function()
        waited = waited + 0.02
        local now = mp.get_property_number("time-pos")
        if (now and before and now ~= before) or waited > 3 then
            timer:kill()
            probe_steps(n > 0 and n - 1 or n + 1)
        end
    end)
end

local function origin_done()
    probe_state = "done"
    if not resume_pause and not o.probe then mp.set_property_bool("pause", false) end
    if o.probe then mp.add_timeout(0.05, function() probe_steps(o.probe_steps) end) end
end

local probe_guard = nil
mp.register_event("start-file", function()
    origin, probe_state, resume = nil, "wait_first", nil
    if probe_guard then probe_guard:kill() end
    -- if mpv never finishes the first-frame probe (an unusual file), marking must not stay blocked: go on with mpv's own clock and say so
    probe_guard = mp.add_timeout(6, function()
        if probe_state ~= "done" then
            origin = origin or 0
            probe_state = "done"
            say("AirCast: could not find the first picture of this file: using mpv's own clock. Check the marks with " .. o.key_list, 6)
        end
    end)
end)

mp.register_event("playback-restart", function()
    if probe_state == "wait_first" then
        resume = mp.get_property_number("time-pos")
        resume_pause = mp.get_property_bool("pause")
        probe_state = "at_zero"
        mp.set_property_bool("pause", true)
        mp.commandv("seek", "0", "absolute+exact")
    elseif probe_state == "at_zero" then
        origin = mp.get_property_number("time-pos")
        if not origin then
            origin = 0
            msg.warn("could not read the time of the first frame")
        end
        if resume and math.abs(resume - origin) > 1e-6 then
            probe_state = "returning"
            mp.commandv("seek", string.format("%.9f", resume), "absolute+exact")
        else
            origin_done()
        end
    elseif probe_state == "returning" then
        origin_done()
    end
end)

-- ---------------------------------------------------------------------------------------------- path mapping (this PC -> AirCast)
-- Returns what to send as "path": the server-side path when a path_map entry matches, else the path RELATIVE to nas_root,
-- else the path as it is (AirCast then says plainly that it is not inside the NAS folder).
local function strip_prefix(path, prefix)
    local a, b = slashes(path), slashes(prefix):gsub("/+$", "")
    local ca, cb = a, b
    if is_windows_path(prefix) then ca, cb = a:lower(), b:lower() end
    if ca == cb then return "" end
    if ca:sub(1, #cb + 1) == cb .. "/" then return a:sub(#cb + 2) end
    return nil
end

local function map_for_server(path)
    for entry in string.gmatch(o.path_map or "", "[^;\r\n]+") do
        local pc, srv = entry:match("^%s*(.-)%s*=%s*(.-)%s*$")
        if pc and srv and pc ~= "" and srv ~= "" then
            local rest = strip_prefix(path, pc)
            if rest then
                srv = slashes(srv):gsub("/+$", "")
                if rest == "" then return srv end
                return srv .. "/" .. rest
            end
        end
    end
    if o.nas_root and o.nas_root ~= "" then
        local rest = strip_prefix(path, o.nas_root)
        if rest and rest ~= "" then return rest end
    end
    return slashes(path)
end

-- ---------------------------------------------------------------------------------------------- marks and pieces
-- A mark is only taken on a paused picture, and its time is counted from the first video frame of the file.
local function mark_time()
    local st = state()
    if not st then say("AirCast: open a file from the NAS first"); return nil end
    if probe_state ~= "done" then say("AirCast: one moment, reading the start of the file..."); return nil end
    if o.require_pause and not mp.get_property_bool("pause") then
        say("AirCast: pause first (space), then step to the exact frame with . and ,", 4)
        return nil
    end
    local t = rel_time()
    if not t or not rational_fps() then say("AirCast: nothing is playing yet"); return nil end
    if t < 0 then t = 0 end
    return t, st
end

local function set_mark(which)
    local t, st = mark_time()
    if not t then return end
    local note = ""
    if which == "in" then
        st.marks_in = t
        if st.marks_out and nearest_frame(st.marks_out) < nearest_frame(t) then note = "   (Out is now before In: set Out again)" end
    else
        st.marks_out = t
        if st.marks_in and nearest_frame(t) < nearest_frame(st.marks_in) then note = "   (Out is before In)" end
    end
    say((which == "in" and "IN " or "OUT ") .. show_pos(t) .. " set" .. note)
end

local function add_piece(quiet)
    local st = state()
    if not st then say("AirCast: open a file from the NAS first"); return false end
    if st.marks_in == nil and st.marks_out == nil then say("AirCast: set In (" .. o.key_in .. ") and Out (" .. o.key_out .. ") first"); return false end
    if st.marks_in == nil then say("AirCast: Out is set but In is not. Press " .. o.key_in .. " at the first frame"); return false end
    if st.marks_out == nil then say("AirCast: In is set but Out is not. Press " .. o.key_out .. " at the last frame"); return false end
    local a, b = nearest_frame(st.marks_in), nearest_frame(st.marks_out)
    if a and b and b < a then say("AirCast: Out is before In. Set one of them again", 4); return false end
    if #st.pieces >= MAX_PIECES then say("AirCast: at most " .. MAX_PIECES .. " pieces per file"); return false end
    table.insert(st.pieces, { in_time = st.marks_in, out_time = st.marks_out })
    local x, y = st.marks_in, st.marks_out
    st.marks_in, st.marks_out = nil, nil
    if not quiet then say("Piece " .. #st.pieces .. " added (" .. length_text(x, y) .. ")") end
    return true
end

local function delete_last()
    local st = state()
    if not st then return end
    if #st.pieces == 0 then say("AirCast: no pieces to delete"); return end
    table.remove(st.pieces)
    say("Last piece deleted. " .. #st.pieces .. " piece" .. (#st.pieces == 1 and "" or "s") .. " left")
end

local function list_pieces()
    local st = state()
    if not st then say("AirCast: open a file from the NAS first"); return end
    local lines = { "AirCast pieces in this file: " .. #st.pieces }
    for i, p in ipairs(st.pieces) do
        if i > 15 then lines[#lines + 1] = "..."; break end
        lines[#lines + 1] = string.format("%d  %s -> %s  (%s)", i, show_pos(p.in_time), show_pos(p.out_time), length_text(p.in_time, p.out_time))
    end
    if st.marks_in then lines[#lines + 1] = "IN set " .. show_pos(st.marks_in) end
    if st.marks_out then lines[#lines + 1] = "OUT set " .. show_pos(st.marks_out) end
    say(table.concat(lines, "\n"), o.list_seconds)
end

local function clear_all()
    local st = state()
    if not st then return end
    local n = #st.pieces
    st.pieces, st.marks_in, st.marks_out = {}, nil, nil
    if st.sent then
        say("Cleared here (" .. n .. " pieces). AirCast still holds what you sent: press " .. o.key_send .. " to clear it there too")
    else
        say("Cleared In/Out and " .. n .. " piece" .. (n == 1 and "" or "s"))
    end
end

-- ---------------------------------------------------------------------------------------------- sending
local function split_args(str)
    local out = {}
    for w in (str or ""):gmatch("%S+") do out[#out + 1] = w end
    return out
end

local function error_text(body, code)
    local j = body and utils.parse_json(body) or nil
    if type(j) == "table" then
        if type(j.detail) == "string" then return j.detail end
        if type(j.detail) == "table" and type(j.detail[1]) == "table" and j.detail[1].msg then return tostring(j.detail[1].msg) end
    end
    if code == "401" then return "token invalid. Check the token in aircast.conf" end
    if code == "000" or code == "" then return "AirCast did not answer. Check the server address and that you are on the newsroom network" end
    return "AirCast refused the request (" .. tostring(code) .. ")"
end

local function show_result(j)
    local lines = { j.message or ("Sent " .. tostring(j.count) .. " pieces to AirCast") }
    if type(j.pieces) == "table" then
        for i, p in ipairs(j.pieces) do
            if i > 12 then lines[#lines + 1] = "..."; break end
            lines[#lines + 1] = string.format("%d  %s -> %s  (%s)", i, tostring(p.in_tc), tostring(p.out_tc), frames_text(p.n_frames or 0))
        end
    end
    if type(j.warnings) == "table" then
        for _, w in ipairs(j.warnings) do lines[#lines + 1] = "WARNING: " .. tostring(w) end
    end
    say(table.concat(lines, "\n"), o.list_seconds)
end

local sending = false

local function send_all()
    local st, path = state()
    if not st then say("AirCast: open a file from the NAS first"); return end
    if sending then say("AirCast: still sending..."); return end
    if o.token == nil or o.token == "" then say("AirCast: no token in aircast.conf. Make one in AirCast (user menu > My mpv token)", 6); return end
    if o.server == "" then say("AirCast: no server= line in aircast.conf", 6); return end
    if probe_state ~= "done" then say("AirCast: one moment, reading the start of the file..."); return end
    if st.marks_in ~= nil and st.marks_out ~= nil then
        if not add_piece(true) then say("AirCast: the marks are not usable: Out is before In", 4); return end     -- both set: they count as the last piece
    elseif st.marks_in ~= nil or st.marks_out ~= nil then
        say("AirCast: only one of In/Out is set. Set the other, or clear with " .. o.key_clear, 5)
        return
    end
    if #st.pieces == 0 and not st.sent then say("AirCast: nothing to send. Mark a range with " .. o.key_in .. " and " .. o.key_out .. ", then " .. o.key_add); return end
    local num, den, fps = rational_fps()
    local items = {}
    for _, pc in ipairs(st.pieces) do
        items[#items + 1] = string.format('{"in_time":%.9f,"out_time":%.9f}', pc.in_time, pc.out_time)
    end
    local body = string.format('{"path":"%s","fps":%s,"client":"aircast.lua %s / mpv %s","duration":%s,"origin":%.9f,"pieces":[%s]}',
        esc_json(map_for_server(path)), fps and string.format("%.9f", fps) or "null", VERSION, esc_json(mp.get_property("mpv-version") or "?"),
        tostring(mp.get_property_number("duration") or "null"), origin or 0, table.concat(items, ","))
    -- the token and the body go to curl on its standard input: they are not on the command line (visible to other users of the PC) and not in a file
    local cfg = table.concat({
        'url = "' .. esc_curl((o.server:gsub("/+$", ""))) .. '/api/mpv/pieces"',
        'header = "Content-Type: application/json"',
        'header = "Authorization: Bearer ' .. esc_curl(o.token) .. '"',
        'data-binary = "' .. esc_curl(body) .. '"',
    }, "\n") .. "\n"
    local args = { o.curl, "-sS", "--max-time", tostring(o.timeout), "-w", "\n%{http_code}", "-K", "-" }
    for _, a in ipairs(split_args(o.curl_extra_args)) do args[#args + 1] = a end
    sending = true
    say("Sending " .. #st.pieces .. " piece" .. (#st.pieces == 1 and "" or "s") .. " to AirCast...", 30)
    mp.command_native_async({ name = "subprocess", playback_only = false, capture_stdout = true, capture_stderr = true,
                              stdin_data = cfg, args = args }, function(success, res, err)
        sending = false
        if not success or not res then say("AirCast: could not start curl (" .. tostring(err) .. ")", 6); return end
        if res.error_string == "init" or res.status == -3 then
            say("AirCast: curl was not found. Install curl or put its full path in aircast.conf (curl=...)", 8)
            return
        end
        local out = res.stdout or ""
        local text, code = out:match("^(.*)\n(%d%d%d)%s*$")
        if not code then
            local why = (res.stderr and res.stderr ~= "") and res.stderr:gsub("[\r\n]+$", "") or "no answer"
            say("AirCast: could not be reached: " .. why, 8)
            return
        end
        if code ~= "200" then say("AirCast: " .. error_text(text, code), 8); return end
        local j = utils.parse_json(text)
        if type(j) ~= "table" then say("AirCast: unreadable answer from the server", 6); return end
        st.sent = (j.count or 0) > 0
        show_result(j)
    end)
end

-- ---------------------------------------------------------------------------------------------- keys
mp.add_key_binding(o.key_in, "aircast-in", function() set_mark("in") end)
mp.add_key_binding(o.key_out, "aircast-out", function() set_mark("out") end)
mp.add_key_binding(o.key_add, "aircast-add", function() add_piece(false) end)
mp.add_key_binding(o.key_delete, "aircast-delete", delete_last)
mp.add_key_binding(o.key_list, "aircast-list", list_pieces)
mp.add_key_binding(o.key_send, "aircast-send", send_all)
mp.add_key_binding(o.key_clear, "aircast-clear", clear_all)
