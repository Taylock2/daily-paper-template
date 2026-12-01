--[[
Daily paper: mirrors the paper's "shelf" into documents/Daily and opens new dailies.

Deploy to /mnt/us/koreader/plugins/dailypaper.koplugin on the Kindle.

Where the shelf comes from:
  GitHub (the cloud version): the issues branch of your private paper repository, read with a
    read-only token. Set it up in /mnt/us/koreader/settings/dailypaper.conf:
        repo=you/daily-paper
        branch=claude/paper-issues
        token=github_pat_...        (fine-grained, this repo only, Contents: read-only)
        stats_repo=you/daily-paper-stats
        stats_token=github_pat_...  (fine-grained, the stats repo only, Contents: read and write)
    With stats_repo set, KOReader's reading statistics are uploaded there after each check, so the
    cloud editor sees what was read. It is a separate repo so the Kindle never holds a token that
    can change the paper's code.
  Home Assistant: without that file, base_url below (HA serves config/www/kindle/ at /local/kindle/).

The shelf:
  index.txt    every issue on the shelf, one file name per line, newest first
  latest.txt   the newest daily issue (am/pm); a new one opens by itself
  <name>.epub  the issues, named <date>_<time>_<edition>.epub

Runs on KOReader start and on wake (at most once per min_interval). Issues that leave the
shelf are deleted here too, except the one open. Tools > Daily paper is for troubleshooting.
]]
local https = require("ssl.https")
local Event = require("ui/event")
local NetworkMgr = require("ui/network/manager")
local UIManager = require("ui/uimanager")
local WidgetContainer = require("ui/widget/container/widgetcontainer")
local ffiutil = require("ffi/util")
local http = require("socket.http")
local lfs = require("libs/libkoreader-lfs")
local logger = require("logger")
local ltn12 = require("ltn12")
local socket = require("socket")
local socketutil = require("socketutil")
local _ = require("gettext")

local CONFIG = {
    base_url = "", -- optional: a local web server with the shelf (e.g. "http://homeassistant.local:8123/local/kindle"), used when there is no GitHub setup
    conf_file = "/mnt/us/koreader/settings/dailypaper.conf",
    folder = "/mnt/us/documents/Daily",
    min_interval = 20 * 60, -- seconds between checks on wake
}

-- Module-level, so it survives the plugin being re-created when documents open/close.
local state = { started = false, last_check = 0, busy = false }

local DailyPaper = WidgetContainer:extend{
    name = "dailypaper",
}

local function say(text)
    local InfoMessage = require("ui/widget/infomessage")
    UIManager:show(InfoMessage:new{ text = text, timeout = 3 })
end

local function trim(s) return (s or ""):match("^%s*(.-)%s*$") end
local function isFile(path) return lfs.attributes(path, "mode") == "file" end
local function validName(n) return n:match("^[%w%-_%.]+%.epub$") ~= nil end
local function isDaily(name) return name:match("_am%.epub$") or name:match("_pm%.epub$") end

local function listLocal()
    local issues = {}
    if lfs.attributes(CONFIG.folder, "mode") ~= "directory" then return issues end
    for entry in lfs.dir(CONFIG.folder) do
        if entry:match("%.epub$") then table.insert(issues, entry) end
    end
    table.sort(issues, function(a, b) return a > b end) -- newest first
    return issues
end

-- dailypaper.conf as a table (key=value lines); empty when the file is missing.
local function readConf()
    local conf = {}
    local fh = io.open(CONFIG.conf_file, "r")
    if not fh then return conf end
    for line in fh:lines() do
        local k, v = line:match("^%s*([%w_]+)%s*=%s*(.-)%s*$")
        if k then conf[k] = v end
    end
    fh:close()
    return conf
end

-- repo/branch/token for the shelf; nil when not set up (then Home Assistant is used).
local function github()
    local conf = readConf()
    if conf.repo and conf.token and conf.token ~= "" then
        conf.branch = conf.branch or "claude/paper-issues"
        return conf
    end
end

local function urlFor(name)
    local gh = github()
    if gh then
        local ref = gh.branch:gsub("/", "%%2F")
        return "https://api.github.com/repos/" .. gh.repo .. "/contents/" .. name .. "?ref=" .. ref, {
            ["Authorization"] = "Bearer " .. gh.token,
            ["Accept"] = "application/vnd.github.raw",
            ["User-Agent"] = "koreader-dailypaper",
        }
    end
    if CONFIG.base_url == "" then return nil, nil end
    return CONFIG.base_url .. "/" .. name, nil
end

local function httpGet(name, sink)
    local url, headers = urlFor(name)
    if not url then return nil end
    socketutil:set_timeout(socketutil.FILE_BLOCK_TIMEOUT, socketutil.FILE_TOTAL_TIMEOUT)
    local requester = url:match("^https:") and https or http
    local code = socket.skip(1, requester.request{ url = url, method = "GET", sink = sink, headers = headers })
    socketutil:reset_timeout()
    return code
end

-- Reading statistics, up to the stats repository (GitHub's contents API: read the current sha, then put).
local STATS_DB = "/mnt/us/koreader/settings/statistics.sqlite3"

local function api(method, url, token, body)
    local out = {}
    local headers = {
        ["Authorization"] = "Bearer " .. token,
        ["Accept"] = "application/vnd.github+json",
        ["User-Agent"] = "koreader-dailypaper",
    }
    local source
    if body then
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = tostring(#body)
        source = ltn12.source.string(body)
    end
    socketutil:set_timeout(socketutil.FILE_BLOCK_TIMEOUT, socketutil.FILE_TOTAL_TIMEOUT)
    local code = socket.skip(1, https.request{ url = url, method = method, headers = headers,
                                               source = source, sink = ltn12.sink.table(out) })
    socketutil:reset_timeout()
    return code, table.concat(out)
end

local function uploadStats()
    local conf = readConf()
    if not (conf.stats_repo and conf.stats_token and conf.stats_token ~= "") then return end
    local mtime = lfs.attributes(STATS_DB, "modification")
    if not mtime or mtime == state.stats_mtime then return end -- nothing new since the last upload
    local fh = io.open(STATS_DB, "rb")
    if not fh then return end
    local data = fh:read("*a")
    fh:close()
    local json = require("json")
    local url = "https://api.github.com/repos/" .. conf.stats_repo .. "/contents/statistics.sqlite3"
    local code, body = api("GET", url, conf.stats_token)
    local sha
    if code == 200 then
        local ok, info = pcall(json.decode, body)
        sha = ok and info and info.sha or nil
    end
    local put = { message = "Reading stats " .. os.date("!%Y-%m-%dT%H:%M:%SZ"),
                  content = require("mime").b64(data), sha = sha }
    code = api("PUT", url, conf.stats_token, json.encode(put))
    if code == 200 or code == 201 then
        state.stats_mtime = mtime
        logger.info("DailyPaper: reading stats uploaded", #data)
    else
        logger.warn("DailyPaper: reading stats upload failed", code)
    end
end

local function fetchText(name)
    local body = {}
    local code = httpGet(name, ltn12.sink.table(body))
    if code ~= 200 then return nil, code end
    return table.concat(body)
end

local function download(name)
    local final = CONFIG.folder .. "/" .. name
    local tmp = final .. ".part"
    local fh = io.open(tmp, "wb")
    if not fh then return false end
    local code = httpGet(name, ltn12.sink.file(fh))
    local size = lfs.attributes(tmp, "size") or 0
    if code == 200 and size > 0 then
        os.rename(tmp, final)
        logger.info("DailyPaper: downloaded", final, size)
        return true
    end
    os.remove(tmp)
    logger.warn("DailyPaper: download failed", name, code)
    return false
end

local function currentFile()
    local r = require("apps/reader/readerui").instance
    return r and r.document and r.document.file
end

local function openIssue(path)
    if not isFile(path) or currentFile() == path then return end
    logger.info("DailyPaper: opening", path)
    require("apps/reader/readerui"):showReader(path)
end

-- A new daily may take over the screen unless a special (or another book) is open.
local function mayInterrupt()
    local cur = currentFile()
    if not cur then return true end
    return cur:sub(1, #CONFIG.folder) == CONFIG.folder and isDaily(cur) ~= nil
end

local function removeIssue(name)
    local path = CONFIG.folder .. "/" .. name
    logger.info("DailyPaper: removing", path)
    os.remove(path)
    local sdr = path:gsub("%.epub$", ".sdr")
    if lfs.attributes(sdr, "mode") == "directory" then ffiutil.purgeDir(sdr) end
end

local function refreshBrowser()
    local fm = require("apps/filemanager/filemanager").instance
    if fm and fm.file_chooser then fm.file_chooser:refreshPath() end
end

local function sync(verbose)
    local index = fetchText("index.txt")
    local latest = trim(fetchText("latest.txt") or "")
    if not index and latest == "" then
        if verbose then say(_("Daily paper: server not reachable.")) end
        return
    end
    lfs.mkdir(CONFIG.folder)
    local names, wanted = {}, {}
    for line in (index or latest):gmatch("[^\r\n]+") do
        line = trim(line)
        if validName(line) then
            table.insert(names, line)
            wanted[line] = true
        end
    end
    local added, new_latest = 0, false
    for _, name in ipairs(names) do
        if not isFile(CONFIG.folder .. "/" .. name) and download(name) then
            added = added + 1
            if name == latest then new_latest = true end
        end
    end
    if index then -- mirror the shelf: drop what the server retired (never the open one)
        local cur = currentFile()
        for _, name in ipairs(listLocal()) do
            if not wanted[name] and CONFIG.folder .. "/" .. name ~= cur then removeIssue(name) end
        end
    end
    refreshBrowser()
    local ok, err = pcall(uploadStats)
    if not ok then logger.warn("DailyPaper: stats upload error", err) end
    if new_latest and mayInterrupt() then
        openIssue(CONFIG.folder .. "/" .. latest)
    elseif added > 0 then
        say(added == 1 and _("1 new issue on the shelf.") or (added .. _(" new issues on the shelf.")))
    elseif verbose then
        say(_("Daily paper: shelf is up to date."))
    end
end

function DailyPaper.check(force, verbose)
    if state.busy then return end
    if not force and os.time() - state.last_check < CONFIG.min_interval then return end
    state.last_check = os.time()
    NetworkMgr:runWhenOnline(function()
        state.busy = true
        local ok, err = pcall(sync, verbose)
        state.busy = false
        if not ok then logger.warn("DailyPaper: error", err) end
    end)
end

function DailyPaper:init()
    if self.ui and self.ui.menu then self.ui.menu:registerToMainMenu(self) end
    if not state.started then
        state.started = true
        UIManager:scheduleIn(2, function()
            -- Start on the newest daily we already have, then check the shelf.
            if mayInterrupt() then
                for _, name in ipairs(listLocal()) do
                    if isDaily(name) then openIssue(CONFIG.folder .. "/" .. name) break end
                end
            end
            DailyPaper.check(true)
        end)
    end
end

-- Paper issues carry their own side margins in their stylesheet, so the front page image can fill
-- the screen: KOReader's side margins are set to zero for these files only (other books keep theirs).
function DailyPaper:onReaderReady()
    local doc = self.ui and self.ui.document
    local file = doc and doc.file or ""
    local isPaper = file:sub(1, #CONFIG.folder) == CONFIG.folder or file:match("/Paper style test[^/]*%.epub$")
    local typeset = self.ui and self.ui.typeset
    if not isPaper or not typeset or not typeset.unscaled_margins then return end
    local m = typeset.unscaled_margins
    if m[1] ~= 0 or m[3] ~= 0 then
        if typeset.configurable then typeset.configurable.h_page_margins = { 0, 0 } end
        self.ui:handleEvent(Event:new("SetPageHorizMargins", { 0, 0 }))
    end
end

function DailyPaper:onResume()
    UIManager:scheduleIn(3, function() DailyPaper.check(false) end)
end

function DailyPaper:addToMainMenu(menu_items)
    menu_items.daily_paper = {
        text = _("Daily paper: check now"),
        sorting_hint = "tools",
        callback = function() DailyPaper.check(true, true) end,
    }
end

return DailyPaper
