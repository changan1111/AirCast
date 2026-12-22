-- AirCast for mpv (build 1.0)
-- Mark one or more In/Out ranges in mpv and send them to AirCast as pieces.
-- Copy this file to mpv's  scripts  folder and aircast.conf to its  script-opts  folder (see docs/MPV_IN_OUT.md).
--
--   i = set In        o = set Out        a = add In/Out as a piece (clears the marks for the next one)
--   d = delete last piece    Ctrl+l = list pieces    Ctrl+s = send ALL pieces of this file to AirCast
--   Ctrl+x = clear everything here
--
-- The script sends only raw facts to AirCast: the file path, the frame rate mpv reports, and for each piece the time of the
-- first included frame (In) and the time of the LAST included frame (Out). AirCast turns times into frame numbers.

local mp = require 'mp'
local utils = require 'mp.utils'
local options = require 'mp.options'

local o = {
    server = "",                        -- AirCast address with its port, no trailing slash (set in aircast.conf)
    token = "",                         -- your personal token (AirCast: user menu > My mpv token)
    nas_root = "",                      -- where the NAS recordings folder is on THIS PC: \\NAS-NAME\INGEST\BASEBAND_INGEST  or  /Volumes/INGEST/BASEBAND_INGEST
    path_map = "",                      -- optional: PC_PREFIX=SERVER_PREFIX, several separated by ;   (normally empty)
    curl = "curl",                      -- name or full path of curl
    timeout = 15,                       -- seconds to wait for AirCast
    osd_seconds = 3,
    list_seconds = 8,
    key_in = "i",
    key_out = "o",
    key_add = "a",
    key_delete = "d",
    key_list = "Ctrl+l",
    key_send = "Ctrl+s",
    key_clear = "Ctrl+x",
}
options.read_options(o, "aircast")

local MAX_PIECES = 50
local store = {}            -- per file: { marks_in, marks_out, pieces = { {in_time, out_time} ... }, sent }

-- ---------------------------------------------------------------------------------------------- small helpers
local function say(text, seconds)
    mp.osd_message(text, seconds or o.osd_seconds)
end

local function is_windows_path(p)
    return p:match("^%a:[/\\]") ~= nil or p:match("^[/\\][/\\]") ~= nil
end

local function slashes(p)
    return (p:gsub("\\", "/"))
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

local function fps_now()
    local f = mp.get_property_number("container-fps")
    if not f or f <= 0 then f = mp.get_property_number("estimated-vf-fps") end
    if not f or f <= 0 then f = mp.get_property_number("video-params/fps") end
    return f
end

-- time in the file as HH:MM:SS:FF (counted from the first frame of the FILE, not the start timecode stored in it)
local function tc(t, fps)
    local nom = math.floor(fps + 0.5)
    local n = math.floor(t * fps + 0.5)
    local ff = n % nom
    local s = math.floor(n / nom)
    return string.format("%02d:%02d:%02d:%02d", math.floor(s / 3600), math.floor(s / 60) % 60, s % 60, ff)
end

-- length of a piece ("7 s 15 f"): both the first and the last frame are included
local function length_text(a, b, fps)
    local nom = math.floor(fps + 0.5)
    local frames = math.floor((b - a) * fps + 0.5) + 1
    return string.format("%d s %d f", math.floor(frames / nom), frames % nom)
end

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
local function set_mark(which)
    local st = state()
    if not st then say("AirCast: open a file from the NAS first"); return end
    local t = mp.get_property_number("time-pos")
    local fps = fps_now()
    if not t or not fps then say("AirCast: nothing is playing yet"); return end
    if which == "in" then st.marks_in = t else st.marks_out = t end
    say((which == "in" and "IN " or "OUT ") .. tc(t, fps) .. " set")
end

local function add_piece(quiet)
    local st = state()
    if not st then say("AirCast: open a file from the NAS first"); return false end
    local fps = fps_now()
    if st.marks_in == nil and st.marks_out == nil then say("AirCast: set In (" .. o.key_in .. ") and Out (" .. o.key_out .. ") first"); return false end
    if st.marks_in == nil then say("AirCast: Out is set but In is not. Press " .. o.key_in .. " at the first frame"); return false end
    if st.marks_out == nil then say("AirCast: In is set but Out is not. Press " .. o.key_out .. " at the last frame"); return false end
    if st.marks_out < st.marks_in then say("AirCast: Out is before In. Set one of them again"); return false end
    if #st.pieces >= MAX_PIECES then say("AirCast: at most " .. MAX_PIECES .. " pieces per file"); return false end
    table.insert(st.pieces, { in_time = st.marks_in, out_time = st.marks_out })
    local a, b = st.marks_in, st.marks_out
    st.marks_in, st.marks_out = nil, nil
    if not quiet then say("Piece " .. #st.pieces .. " added (" .. length_text(a, b, fps or 25) .. ")") end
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
    local fps = fps_now() or 25
    local lines = { "AirCast pieces in this file: " .. #st.pieces }
    for i, p in ipairs(st.pieces) do
        if i > 15 then lines[#lines + 1] = "..."; break end
        lines[#lines + 1] = string.format("%d  %s -> %s  (%s)", i, tc(p.in_time, fps), tc(p.out_time, fps), length_text(p.in_time, p.out_time, fps))
    end
    if st.marks_in then lines[#lines + 1] = "IN set " .. tc(st.marks_in, fps) end
    if st.marks_out then lines[#lines + 1] = "OUT set " .. tc(st.marks_out, fps) end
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
local function temp_dir()
    return os.getenv("TEMP") or os.getenv("TMP") or os.getenv("TMPDIR") or "/tmp"
end

local function error_text(body, code)
    local j = body and utils.parse_json(body) or nil
    if type(j) == "table" and type(j.detail) == "string" then return j.detail end
    if code == "401" then return "token invalid. Check the token in aircast.conf" end
    if code == "000" or code == "" then return "AirCast did not answer. Check the server address and that you are on the newsroom network" end
    return "AirCast refused the request (" .. tostring(code) .. ")"
end

local function show_result(j, fps)
    local lines = { j.message or ("Sent " .. tostring(j.count) .. " pieces to AirCast") }
    if type(j.pieces) == "table" then
        for i, p in ipairs(j.pieces) do
            if i > 12 then lines[#lines + 1] = "..."; break end
            lines[#lines + 1] = string.format("%d  %s -> %s  (%s)", i, tostring(p.in_tc), tostring(p.out_tc), length_text(0, (p.n_frames - 1) / (fps or 25), fps or 25))
        end
    end
    if type(j.warnings) == "table" then
        for _, w in ipairs(j.warnings) do lines[#lines + 1] = "WARNING: " .. tostring(w) end
    end
    say(table.concat(lines, "\n"), o.list_seconds)
end

local function send_all()
    local st, path = state()
    if not st then say("AirCast: open a file from the NAS first"); return end
    if o.token == nil or o.token == "" then say("AirCast: no token in aircast.conf. Make one in AirCast (user menu > My mpv token)", 6); return end
    if st.marks_in ~= nil and st.marks_out ~= nil then
        if not add_piece(true) then return end                  -- In and Out are both set: they count as the last piece
    elseif st.marks_in ~= nil or st.marks_out ~= nil then
        say("AirCast: only one of In/Out is set. Set the other, or clear with " .. o.key_clear, 5)
        return
    end
    if o.server == "" then say("AirCast: no server= line in aircast.conf", 6); return end
    if #st.pieces == 0 and not st.sent then say("AirCast: nothing to send. Mark a range with " .. o.key_in .. " and " .. o.key_out .. ", then " .. o.key_add); return end
    local fps = fps_now()
    local body = utils.format_json({ path = map_for_server(path), fps = fps, pieces = st.pieces })
    if not body then say("AirCast: could not prepare the request"); return end
    local dir = temp_dir()
    local body_file = utils.join_path(dir, "aircast_mpv_body.json")
    local f = io.open(body_file, "wb")
    if not f then say("AirCast: cannot write a temporary file in " .. dir, 6); return end
    f:write(body)
    f:close()
    local url = (o.server:gsub("/+$", "")) .. "/api/mpv/pieces"
    say("Sending " .. #st.pieces .. " piece" .. (#st.pieces == 1 and "" or "s") .. " to AirCast...", 30)
    mp.command_native_async({
        name = "subprocess", playback_only = false, capture_stdout = true, capture_stderr = true,
        args = { o.curl, "-sS", "--max-time", tostring(o.timeout), "-H", "Authorization: Bearer " .. o.token, "-H", "Content-Type: application/json", "--data-binary", "@" .. body_file,
                 "-w", "\n%{http_code}", url },
    }, function(success, res, err)
        os.remove(body_file)
        if not success or not res then say("AirCast: could not start curl (" .. tostring(err) .. ")", 6); return end
        if res.error_string == "init" or res.status == -3 then
            say("AirCast: curl was not found. Install curl or put its full path in aircast.conf (curl=...)", 8)
            return
        end
        local out = res.stdout or ""
        local text, code = out:match("^(.*)\n(%d%d%d)%s*$")
        if not code then
            local why = (res.stderr and res.stderr ~= "") and res.stderr:gsub("%s+$", "") or "no answer"
            say("AirCast: " .. why, 8)
            return
        end
        if code ~= "200" then say("AirCast: " .. error_text(text, code), 8); return end
        local j = utils.parse_json(text)
        if type(j) ~= "table" then say("AirCast: unreadable answer from the server", 6); return end
        st.sent = (j.count or 0) > 0
        show_result(j, fps)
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
