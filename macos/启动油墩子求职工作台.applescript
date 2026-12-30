-- 油墩子求职工作台 · macOS 桌面启动器
-- 双击后：已运行则打开页面；未运行则后台启动本地服务，健康检查通过后打开页面。
-- 只启动 127.0.0.1 上的本机工作台，不做自动登录、自动投递或自动 AI 调用。

property appName : "油墩子求职工作台"

on run
	try
		set resourcesPath to (POSIX path of (path to me)) & "Contents/Resources/"
		set rootPath to read (POSIX file (resourcesPath & "project-root.txt")) as «class utf8»
		if rootPath ends with linefeed then set rootPath to text 1 thru -2 of rootPath
		set launcherPath to resourcesPath & "start_jobkit.sh"
		do shell script "JOBKIT_ROOT=" & quoted form of rootPath & " /bin/bash " & quoted form of launcherPath
	on error errMsg number errNum
		set detail to errMsg
		try
			set errorFile to (POSIX path of (path to home folder)) & "Library/Logs/YoudunziJobkit/launch-error.txt"
			set detail to read (POSIX file errorFile) as «class utf8»
		end try
		if (length of detail) > 900 then set detail to text 1 thru 900 of detail
		display dialog "没能打开油墩子求职工作台。" & return & return & detail buttons {"好"} default button 1 with title appName with icon stop
	end try
end run
