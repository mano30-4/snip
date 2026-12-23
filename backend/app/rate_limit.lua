-- input
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local seconds  = tonumber(ARGV[2])
local request_id = ARGV[3]

-- time
local time = redis.call("Time")
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local window = seconds * 1000000

-- removing expired requests
redis.call("ZREMRANGEBYSCORE",key,"-inf",now-window)

local count = redis.call("ZCARD",key)

if count >= limit then
    return 0
end

redis.call("ZADD",key,now,request_id)
redis.call("EXPIRE",key,seconds)

return 1

