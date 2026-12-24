"""Editorial local cards. Sources checked 2026-10-15, never presented as live news."""
ITEMS = []


def add(category, title, text, action="curious", source="", answer=""):
    ITEMS.append({"id": f"{category}-{len(ITEMS):03d}", "category": category,
                  "title": title, "text": text, "action": action, "source": source,
                  "answer": answer, "verified_at": "2026-10-15" if source else "",
                  "kind": "资料摘编" if source else "原创练习 / 娱乐内容"})


for title, text, source in [
    ("金星的日与年", "金星绕轴自转一圈约需 243 个地球日，绕太阳一圈约需 225 天。这里的‘一天’指恒星自转周期，并非太阳日。", "https://science.nasa.gov/venus/venus-facts/"),
    ("最热的行星", "金星不是离太阳最近的行星，却是太阳系最热的行星，浓厚的大气带来强烈的温室效应。", "https://science.nasa.gov/venus/venus-facts/"),
    ("金星的旋转方向", "金星的旋转方向与多数行星相反；从金星表面看，太阳会从西边升起。", "https://science.nasa.gov/venus/venus-facts/"),
    ("火星的红色", "火星的红色外观与表面铁矿物氧化有关。", "https://science.nasa.gov/mars/facts/"),
    ("火星的一天", "一个火星太阳日称为 sol，约 24.6 小时，比地球的一天稍长。", "https://science.nasa.gov/mars/facts/"),
    ("火星有两个月亮", "火星的两颗卫星是 Phobos 和 Deimos。", "https://science.nasa.gov/mars/facts/"),
    ("随机也有边界", "Python random 产生伪随机数，适合小游戏和洗牌，不适合密码或安全令牌。安全用途应使用 secrets。", "https://docs.python.org/3/library/random.html"),
    ("洗牌与抽样", "random.shuffle 会原地打乱列表；random.sample 返回不放回抽样的结果。这也是神秘口袋减少重复的思路。", "https://docs.python.org/3/library/random.html"),
]:
    add("知识", title, text, "book", source)

for title, text in [
    ("I'm working on it.", "意思：我正在处理。例：I'm working on my first Python project. 换成你现在正在做的事，读两遍。"),
    ("Could you walk me through it?", "意思：你能一步步讲解吗？适合请同学解释代码。比只说 I don't understand 更具体。"),
    ("That makes sense.", "意思：这说得通／我理解了。用它回应一次你刚听懂的解释。"),
    ("Let me double-check.", "意思：让我再确认一下。例：Let me double-check the deadline. 用在核对时间或数据时。"),
    ("I'm still getting the hang of it.", "意思：我还在慢慢上手。例：I'm still getting the hang of coding. 练习说出你正在学习的技能。"),
    ("Let's call it a day.", "意思：今天就到这里吧。适合结束一天的学习或工作。"),
    ("Could you clarify what you mean?", "意思：能进一步解释你的意思吗？适合讨论中礼貌追问。"),
    ("I'll give it a shot.", "意思：我会试试看。给自己一个小挑战，然后说出这句话。"),
    ("It's on the tip of my tongue.", "意思：话就在嘴边，但一时想不起来。描述突然忘记单词的时刻。"),
    ("I'm a bit tied up right now.", "意思：我现在有点忙。例：Can I get back to you later? 接一句说明什么时候回复。"),
    ("What do you have in mind?", "意思：你有什么想法／打算？邀请队友具体说说计划。"),
    ("I'm leaning towards…", "意思：我比较倾向于……。练习谈两种学习方法，并说明倾向哪一种。"),
]:
    add("英语", title, text, "book")

for title, text, answer in [
    ("两分钟教练", "不用术语，向‘完全没学过的人’解释什么是变量。两分钟后写一句更简洁的解释。", "开放练习：好的解释通常包含可变化的值、一个名字和具体例子。"),
    ("三次比较", "有 8 个重量相同外观的球，其中 1 个较重。用天平最少几次能保证找出来？", "2 次：先 3 对 3；相等则比较剩余 2 个，不等则在较重组中比较 1 对 1。"),
    ("倒过来的代码", "把 12345 倒序输出，不使用字符串切片。先口述思路，再写一个小程序。", "重复取 n % 10，再用 n //= 10 去掉最后一位。"),
    ("四个连续整数", "四个连续整数的和是 2026，它们是什么？", "505、506、507、508。令首项 x，则 4x + 6 = 2026。"),
    ("乘法小谜题", "一个正整数乘 3 比乘 2 大 17。这个数是什么？", "17，因为 3x − 2x = x。"),
    ("错在哪里", "平均数变高是否意味着每一个人的数值都变高？试着写一个反例。", "不一定，例如 [1, 5] 变成 [0, 8]，均值提高但第一个数降低。"),
    ("一页银行流程", "选一个生活中的银行业务，用 5 个步骤写清楚流程，再找出最值得自动化的一步。", "开放挑战：先描述现状，再讨论自动化成本、错误处理和权限。"),
    ("三句话的英文介绍", "用英语介绍自己：专业、正在学习的技能、想尝试的项目。每句少于 15 个词。", "参考：I study fintech. I'm learning programming and AI. I'd like to build a budgeting app."),
    ("三分钟整理", "在当前笔记中挑出 3 个不知道的词。只查询第一个，然后用自己的话写下解释。", "开放练习：小步完成比一次打开许多页面更容易坚持。"),
    ("设计一个测试", "写一个判断数字是否为偶数的函数，并列出 3 个有意义的测试输入。", "可选：0、负偶数、正奇数；说明各自验证哪种行为。"),
]:
    add("挑战", title, text, "curious", answer=answer)

for title, text, link in [
    ("MDN 学习区", "从网页结构、样式到 JavaScript 的学习入口。挑一篇与你当前进度相符的内容。", "https://developer.mozilla.org/en-US/docs/Learn_web_development"),
    ("Python 官方教程", "官方教程适合配合动手练习阅读；初学时可先看控制流与数据结构。", "https://docs.python.org/3/tutorial/"),
    ("MIT OpenCourseWare", "MIT 公开课程资料入口。课程难度不同，先看先修要求，再决定是否适合当前阶段。", "https://ocw.mit.edu/"),
    ("Project Gutenberg", "电子书资源入口。读英文时可先挑短篇；使用前留意你所在地区的版权规则。", "https://www.gutenberg.org/"),
    ("British Council 英语", "英国文化教育协会的英语学习入口。选择与你水平相符的材料。", "https://www.britishcouncil.org/english"),
    ("NASA 火星资料", "适合练习阅读科学类英语。挑一个小段，记录 3 个词，然后复述主要内容。", "https://science.nasa.gov/mars/facts/"),
]:
    add("资源", title, text, "phone", link)

for title, text in [
    ("预算应用的第一步", "灵感：只做‘记一笔支出’和‘看今日总额’。给它一个清晰的完成条件，然后再考虑 AI。"),
    ("课堂术语卡", "灵感：把这周出现的 5 个金融科技术语做成双语卡片，每张加一个自己的例子。"),
    ("校园活动小助手", "灵感：做一个只收录你手动确认过的活动链接的小页面，按截止时间排序。"),
    ("一句话项目", "灵感：用‘帮助谁、解决什么、怎样判断成功’写一句项目简介。"),
    ("给未来的自己", "灵感：记下今天最困惑的一点。七天后再看，补上新的解释。"),
    ("一分钟故事", "写作提示：一只会把时间藏进口袋的小猫，在考试前把口袋弄丢了。接着写 100 字。"),
    ("奇怪的问题", "如果电梯按钮每天换一种语言，你会怎样设计一个所有人都能用的界面？"),
    ("咖啡馆实验", "想象一个只收取‘一个好问题’作为费用的咖啡馆。你会带什么问题去？"),
]:
    add("灵感", title, text, "coffee")

for title, text in [
    ("程序员的小猫", "原创小笑话：小猫问程序员怎么才能不掉毛。程序员说：先别急着优化，给我一个最小复现。"),
    ("变量的一天", "原创小故事：变量今天想换个值。常量说：你去吧，我守住初心。"),
    ("桌宠宣言", "Jett：我今天的 KPI 是守住你的桌角，以及在你伸懒腰时认真鼓掌。"),
    ("风的口袋", "原创小故事：Jett 捡到一阵迷路的风，把它放进口袋。第二天口袋里长出了一封没有邮票的信。"),
    ("猫的审批", "原创小笑话：小猫把键盘踩了一遍，说：代码我已经审过了，全部是 paw-sitive。"),
    ("今日娱乐签 · 好奇", "仅供娱乐：今天的幸运道具是一个好问题。试着把‘我不会’改成‘第一步是什么’。"),
    ("今日娱乐签 · 小步", "仅供娱乐：今天的幸运数字是 1。完成一个小任务就算赢，不是预测或投资建议。"),
    ("今日娱乐签 · 猫咪", "仅供娱乐：抽到了小猫卡。把肩膀放松，给自己一个小小的休息。"),
]:
    add("娱乐", title, text, "cat")
