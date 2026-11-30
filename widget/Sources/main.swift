import SwiftUI
import AppKit
import Combine

// MARK: - 数据模型（对应 core/store.py 产出的 snapshot.json）

struct TodoItem: Codable, Identifiable {
    let id: String
    let title: String
    let course: String?
    let due: String?
    let done: Bool
    let source: String
    let url: String?
    let note: String?
    /// 平台侧的提交状态。为 true 时完成态以平台为准，本地取消勾选无效
    let submitted: Bool?
    // 跨天事件用：开始 / 结束 / 倒计时锚点 / 阶段（upcoming|ongoing|ended）
    let start: String?
    let end: String?
    let anchor: String?
    let phase: String?
}

struct Counts: Codable {
    let total: Int
    let open: Int
    let overdue: Int
    let today: Int
    let manual: Int
    let platform: Int
}

struct Snapshot: Codable {
    let updated_at: String
    let counts: Counts
    let items: [TodoItem]
    let archived: [TodoItem]?
    /// 全部跨天活动，含还没进入提前量的
    let events: [TodoItem]?
    /// 校内通知（由 portal.py 抓取 + 打分）
    let notices: [Notice]?
}

struct Notice: Codable, Identifiable {
    let title: String
    let url: String
    let date: String
    let score: Int?
    let tag: String?
    let reason: String?
    var id: String { url }
}

// MARK: - 时间处理

enum Due {
    static let tz = TimeZone(identifier: "Asia/Shanghai") ?? .current

    static func parse(_ raw: String?) -> Date? {
        guard let raw, !raw.isEmpty else { return nil }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime]
        if let d = iso.date(from: raw) { return d }

        let isoFrac = ISO8601DateFormatter()
        isoFrac.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = isoFrac.date(from: raw) { return d }

        // 兜底：平台原生格式
        for fmt in ["yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm", "yyyy-MM-dd"] {
            let df = DateFormatter()
            df.dateFormat = fmt
            df.timeZone = tz
            df.locale = Locale(identifier: "en_US_POSIX")
            if let d = df.date(from: raw) { return d }
        }
        return nil
    }

    /// 剩余时间的人话表达。负数表示已超期。
    static func human(_ seconds: Double) -> String {
        let a = Int(abs(seconds))
        let d = a / 86400
        let h = (a % 86400) / 3600
        let m = (a % 3600) / 60
        let s = a % 60
        if d > 0 { return "\(d)天\(h)小时" }
        if h > 0 { return "\(h)小时\(m)分" }
        if m > 0 { return "\(m)分\(s)秒" }
        return "\(s)秒"
    }

    enum Band { case overdue, today, soon, week, later, none }

    static func band(_ seconds: Double?) -> Band {
        guard let seconds else { return .none }
        if seconds < 0 { return .overdue }
        if seconds < 86400 { return .today }
        if seconds < 3 * 86400 { return .soon }
        if seconds < 7 * 86400 { return .week }
        return .later
    }
}

// MARK: - 数据存储

final class Store: ObservableObject {
    @Published var snapshot: Snapshot?
    @Published var loadError: String?
    @Published var busy = false
    @Published var actionError: String?

    let dataDir: URL
    private var mtime: Date?

    var snapshotURL: URL { dataDir.appendingPathComponent("snapshot.json") }
    var manualURL: URL { dataDir.appendingPathComponent("manual.json") }
    private var rootDir: URL { dataDir.deletingLastPathComponent() }
    var storeScript: URL { rootDir.appendingPathComponent("core/store.py") }
    private var fetchScript: URL { rootDir.appendingPathComponent("core/fetch.py") }

    init() {
        if let custom = ProcessInfo.processInfo.environment["BUPT_TODO_DATA"] {
            dataDir = URL(fileURLWithPath: custom)
        } else {
            // 数据放在应用支持目录，与源码目录解耦：
            // 项目目录只作开发用，删掉也不影响已装好的应用
            dataDir = URL(fileURLWithPath: NSHomeDirectory())
                .appendingPathComponent("Library/Application Support/BuptTodo/data")
        }
        bootstrapScripts()
        reload(force: true)
    }

    /// 首次运行时把 app 内置的 Python 脚本铺到 Application Support，
    /// 这样只要拖走 .app 也能用，不依赖安装脚本
    private func bootstrapScripts() {
        let fm = FileManager.default
        guard let src = Bundle.main.resourceURL?.appendingPathComponent("scripts") else { return }
        try? fm.createDirectory(at: dataDir, withIntermediateDirectories: true)
        for sub in ["core", "probe"] {
            let from = src.appendingPathComponent(sub)
            let to = rootDir.appendingPathComponent(sub)
            guard fm.fileExists(atPath: from.path),
                  !fm.fileExists(atPath: to.path) else { continue }
            try? fm.copyItem(at: from, to: to)
        }
    }

    func reload(force: Bool = false) {
        let attrs = try? FileManager.default.attributesOfItem(atPath: snapshotURL.path)
        let modified = attrs?[.modificationDate] as? Date
        if !force, let modified, modified == mtime { return }
        mtime = modified

        do {
            let data = try Data(contentsOf: snapshotURL)
            let decoder = JSONDecoder()
            snapshot = try decoder.decode(Snapshot.self, from: data)
            loadError = nil
        } catch {
            loadError = "读不到数据：\(error.localizedDescription)"
        }
    }

    // MARK: 手动条目的写操作
    // 统一先改 manual.json，再让 Python 重算快照，避免两边合并逻辑分叉

    static let iso: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()

    private func loadManual() -> [[String: Any]] {
        guard let data = try? Data(contentsOf: manualURL),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let items = obj["items"] as? [[String: Any]] else { return [] }
        return items
    }

    private func saveManual(_ items: [[String: Any]]) throws {
        let payload: [String: Any] = [
            "items": items,
            "updated_at": Self.iso.string(from: Date()),
        ]
        let out = try JSONSerialization.data(withJSONObject: payload,
                                             options: [.prettyPrinted, .withoutEscapingSlashes])
        try out.write(to: manualURL, options: .atomic)
    }

    func addManual(title: String, note: String, due: Date, start: Date? = nil, end: Date? = nil,
                   completion: @escaping (String?) -> Void) {
        let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { completion("标题不能为空"); return }

        var items = loadManual()
        items.append([
            "id": "manual-" + UUID().uuidString.prefix(8).lowercased(),
            "source": "manual",
            "title": trimmed,
            "course": NSNull(),
            "due": start == nil ? Self.iso.string(from: due) : NSNull(),
            "start": start.map { Self.iso.string(from: $0) } ?? NSNull(),
            "end": end.map { Self.iso.string(from: $0) } ?? NSNull(),
            "note": note,
            "created_at": Self.iso.string(from: Date()),
        ])
        do {
            try saveManual(items)
        } catch {
            completion("写入失败：\(error.localizedDescription)")
            return
        }
        runMerge { err in
            self.reload(force: true)
            completion(err)
        }
    }

    func updateManual(_ id: String, title: String, note: String, due: Date,
                      start: Date? = nil, end: Date? = nil,
                      completion: @escaping (String?) -> Void) {
        var items = loadManual()
        guard let idx = items.firstIndex(where: { ($0["id"] as? String) == id }) else {
            completion("没找到这条待办")
            return
        }
        items[idx]["title"] = title.trimmingCharacters(in: .whitespacesAndNewlines)
        items[idx]["note"] = note
        items[idx]["due"] = start == nil ? Self.iso.string(from: due) : NSNull()
        items[idx]["start"] = start.map { Self.iso.string(from: $0) } ?? NSNull()
        items[idx]["end"] = end.map { Self.iso.string(from: $0) } ?? NSNull()
        do {
            try saveManual(items)
        } catch {
            completion("写入失败：\(error.localizedDescription)")
            return
        }
        runMerge { err in
            self.reload(force: true)
            completion(err)
        }
    }

    /// 勾选完成写进 overrides，平台下次重抓也不会把勾冲掉
    func setDone(_ id: String, done: Bool) {
        run(script: storeScript,
            args: ["done", id] + (done ? [] : ["--undo"])) { err in
            if let err { self.actionError = err }
            self.reload(force: true)
        }
    }

    /// 删除手动条目（活动管理里用）
    func removeManual(_ id: String) {
        run(script: storeScript, args: ["rm", id]) { err in
            if let err { self.actionError = err }
            self.reload(force: true)
        }
    }

    /// 手动刷新：跑一次采集脚本（token 过期会自动用钥匙串密码重登）
    func refresh() {
        guard !busy else { return }
        busy = true
        actionError = nil
        run(script: fetchScript, args: []) { err in
            self.busy = false
            if let err { self.actionError = err }
            self.reload(force: true)
        }
    }

    /// 归档：平台重新抓取后也不会再冒出来
    func archive(_ id: String, hidden: Bool = true) {
        run(script: storeScript, args: [hidden ? "archive" : "unarchive", id]) { err in
            if let err { self.actionError = err }
            self.reload(force: true)
        }
    }

    func unarchive(_ id: String) {
        archive(id, hidden: false)
    }

    private func runMerge(completion: @escaping (String?) -> Void) {
        run(script: storeScript, args: ["merge"], completion: completion)
    }

    private func run(script: URL, args: [String],
                     completion: @escaping (String?) -> Void) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        p.arguments = ["python3", script.path] + args
        p.currentDirectoryURL = rootDir
        // GUI 应用的 PATH 很窄，默认只能找到 Xcode 自带的 python3.9。
        // 优先用 /usr/local/bin 下的新版解释器；找不到也能跑，脚本已兼容 3.9。
        var env = ProcessInfo.processInfo.environment
        env["PATH"] = "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
        p.environment = env
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        p.terminationHandler = { proc in
            // 子进程已退出，此时读完管道不会阻塞
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            let text = String(data: data, encoding: .utf8) ?? ""
            DispatchQueue.main.async {
                if proc.terminationStatus == 0 {
                    completion(nil)
                } else {
                    completion(Self.summarize(text, code: proc.terminationStatus))
                }
            }
        }
        do { try p.run() } catch {
            completion("无法运行 Python：\(error.localizedDescription)")
        }
    }

    /// 把脚本输出压缩成一行人类可读的错误，别再只给个退出码
    private static func summarize(_ output: String, code: Int32) -> String {
        let lines = output
            .split(separator: "\n")
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }

        if let hit = lines.last(where: { $0.hasPrefix("[失败]") }) {
            return String(hit.prefix(120))
        }
        if let tail = lines.last, tail.count > 2 {
            return String(tail.prefix(120))
        }
        return "失败（退出码 \(code)）"
    }
}

// MARK: - 视图

struct CardView: View {
    @ObservedObject var store: Store
    var onAdd: () -> Void = {}
    var onEdit: (TodoItem) -> Void = { _ in }

    @State private var showArchive = false
    @State private var showDone = false
    @State private var showEvents = false
    @State private var showNotices = false

    private var inSubView: Bool { showArchive || showDone || showEvents || showNotices }

    private var noticeItems: [Notice] {
        store.snapshot?.notices ?? []
    }

    private var eventItems: [TodoItem] {
        (store.snapshot?.events ?? []).sorted { a, b in
            let da = Due.parse(a.start) ?? .distantFuture
            let db = Due.parse(b.start) ?? .distantFuture
            return da < db
        }
    }

    private var doneItems: [TodoItem] {
        (store.snapshot?.items ?? [])
            .filter { $0.done }
            .sorted { a, b in
                let da = Due.parse(a.due) ?? .distantPast
                let db = Due.parse(b.due) ?? .distantPast
                return da > db
            }
    }

    private var archivedItems: [TodoItem] {
        store.snapshot?.archived ?? []
    }

    /// 排序用的时间点：活动看锚点（未开始=开始时间，进行中=结束时间），
    /// 普通待办看截止时间。统一按时间先后排，不再按紧急程度分组。
    private func sortTime(_ item: TodoItem) -> Date {
        if let anchor = item.anchor, let d = Due.parse(anchor) { return d }
        return Due.parse(item.due) ?? .distantFuture
    }

    private var openItems: [TodoItem] {
        guard let snap = store.snapshot else { return [] }
        return snap.items
            .filter { !$0.done }
            .sorted { sortTime($0) < sortTime($1) }
    }

    /// 重绘周期按「最近一条待办的剩余时间」决定，避免无意义的每秒重绘。
    /// 没有临近任务时机器几乎不动。
    private var tickPeriod: Double {
        let now = Date()
        let nearest = openItems
            .compactMap { Due.parse($0.due) }
            .map { $0.timeIntervalSince(now) }
            .filter { $0 > 0 }
            .min()
        guard let nearest else { return 60 }
        if nearest < 3600 { return 1 }       // 1 小时内：秒级
        if nearest < 86400 { return 5 }      // 1 天内：5 秒
        return 30                            // 更远：30 秒够了
    }

    var body: some View {
        TimelineView(.periodic(from: .now, by: tickPeriod)) { context in
            content(now: context.date)
        }
        .frame(width: 340, height: 452)
        .background(VisualEffect())
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 18, style: .continuous)
                .strokeBorder(Color.primary.opacity(0.08), lineWidth: 0.5)
        )
        .onReceive(Timer.publish(every: 5, on: .main, in: .common).autoconnect()) { _ in
            store.reload()
        }
        .contextMenu {
            Button("刷新") { store.refresh() }
            Button("新建待办") { onAdd() }
            Divider()
            Button("退出 BuptTodo") { NSApp.terminate(nil) }
        }
    }

    @ViewBuilder
    private func content(now: Date) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider().opacity(0.4)

            if showNotices {
                noticeList
            } else if showEvents {
                eventList(now: now)
            } else if showDone {
                doneList(now: now)
            } else if showArchive {
                archiveList
            } else if let err = store.loadError {
                Text(err)
                    .font(.system(size: 12))
                    .foregroundStyle(.secondary)
                    .padding(16)
                Spacer(minLength: 0)
            } else if openItems.isEmpty {
                VStack(spacing: 6) {
                    Text("没有待办")
                        .font(.system(size: 14, weight: .medium))
                    Text("点 + 添加一条，或点 ↻ 从平台同步")
                        .font(.system(size: 11))
                        .foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity)
                .padding(.top, 40)
                Spacer(minLength: 0)
            } else {
                ScrollView(showsIndicators: false) {
                    LazyVStack(spacing: 0) {
                        ForEach(openItems) { item in
                            RowView(item: item, now: now,
                                    onToggle: { store.setDone(item.id, done: !item.done) },
                                    onArchive: { store.archive(item.id) },
                                    onEdit: { onEdit(item) })
                            Divider().opacity(0.25).padding(.leading, 14)
                        }
                    }
                }
            }

            footer
        }
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(sectionTitle)
                .font(.system(size: 15, weight: .semibold))
            if inSubView {
                Text("\(sectionCount)")
                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 1)
                    .background(Capsule().fill(Color.secondary))
            } else if let c = store.snapshot?.counts {
                Text("\(c.open)")
                    .font(.system(size: 13, weight: .semibold, design: .rounded))
                    .foregroundStyle(.white)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 1)
                    .background(
                        Capsule().fill(c.overdue > 0 ? Color.red : Color.accentColor)
                    )
                if c.overdue > 0 {
                    Text("\(c.overdue) 超期")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(.red)
                }
            }
            Spacer()

            homeButton

            if inSubView {
                Button {
                    withAnimation(.easeOut(duration: 0.15)) {
                        showArchive = false
                        showDone = false
                        showEvents = false
                        showNotices = false
                    }
                } label: {
                    Image(systemName: "chevron.left")
                        .font(.system(size: 14, weight: .medium))
                        .foregroundStyle(Color.accentColor)
                        .frame(width: 24, height: 24)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("返回待办")
            } else {
                // 次要视图收进「更多」菜单，避免标题栏图标扎堆
                Menu {
                    Button {
                        withAnimation(.easeOut(duration: 0.15)) {
                            showNotices = true; showEvents = false; showDone = false; showArchive = false
                        }
                    } label: {
                        Label("校内通知", systemImage: "bell.badge")
                    }
                    Button {
                        withAnimation(.easeOut(duration: 0.15)) {
                            showEvents = true; showDone = false; showArchive = false; showNotices = false
                        }
                    } label: {
                        Label("活动", systemImage: "calendar")
                    }
                    Button {
                        withAnimation(.easeOut(duration: 0.15)) {
                            showDone = true; showArchive = false; showEvents = false; showNotices = false
                        }
                    } label: {
                        Label("已完成", systemImage: "checkmark.circle")
                    }
                    Button {
                        withAnimation(.easeOut(duration: 0.15)) {
                            showArchive = true; showDone = false; showEvents = false; showNotices = false
                        }
                    } label: {
                        Label("已归档", systemImage: "archivebox")
                    }
                } label: {
                    Image(systemName: "ellipsis.circle")
                        .font(.system(size: 15, weight: .medium))
                        .foregroundStyle(Color.secondary)
                        .frame(width: 24, height: 24)
                        .contentShape(Rectangle())
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .fixedSize()
                .help("更多")
                .padding(.trailing, 2)

                refreshButton
                addButton
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 14)
        .padding(.bottom, 10)
    }

    private var refreshButton: some View {
        Button {
            store.refresh()
        } label: {
            if store.busy {
                ProgressView().controlSize(.small).scaleEffect(0.7)
                    .frame(width: 24, height: 24)
            } else {
                Image(systemName: "arrow.clockwise")
                    .font(.system(size: 14, weight: .medium))
                    .foregroundStyle(Color.secondary)
                    .frame(width: 24, height: 24)
                    .contentShape(Rectangle())
            }
        }
        .buttonStyle(.plain)
        .disabled(store.busy)
        .help("手动刷新待办")
        .padding(.trailing, 4)
    }

    private var homeButton: some View {
        Button {
            if let u = URL(string: Self.homeURL) { NSWorkspace.shared.open(u) }
        } label: {
            Image(systemName: "house")
                .font(.system(size: 14, weight: .medium))
                .foregroundStyle(Color.secondary)
                .frame(width: 24, height: 24)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("打开我的主页")
        .padding(.trailing, 4)
    }

    // 云邮主页；roleId 在登录后由 userroledomaindept 接口返回
    static let homeURL = "https://ucloud.bupt.edu.cn/uclass/#/student/homePage?roleId=1318863781576577025"

    private var addButton: some View {
        Button {
            onAdd()
        } label: {
            Image(systemName: "plus")
                .font(.system(size: 15, weight: .medium))
                .foregroundStyle(Color.secondary)
                .frame(width: 24, height: 24)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help("新建待办")
    }

    @ViewBuilder
    private var noticeList: some View {
        if noticeItems.isEmpty {
            VStack(spacing: 6) {
                Text("还没有通知")
                    .font(.system(size: 14, weight: .medium))
                Text("点 ↻ 同步后会自动抓取校内通知")
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
            .padding(.top, 40)
            Spacer(minLength: 0)
        } else {
            ScrollView(showsIndicators: false) {
                LazyVStack(spacing: 0) {
                    ForEach(noticeItems) { n in
                        NoticeRow(notice: n)
                        Divider().opacity(0.25).padding(.leading, 14)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func eventList(now: Date) -> some View {
        if eventItems.isEmpty {
            VStack(spacing: 6) {
                Text("还没有活动")
                    .font(.system(size: 14, weight: .medium))
                Text("点 + 打开「多日活动」即可添加")
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
            .padding(.top, 40)
            Spacer(minLength: 0)
        } else {
            ScrollView(showsIndicators: false) {
                LazyVStack(spacing: 0) {
                    ForEach(eventItems) { item in
                        EventRow(item: item, now: now,
                                 onEdit: { onEdit(item) },
                                 onArchive: { store.archive(item.id) },
                                 onDelete: { store.removeManual(item.id) })
                        Divider().opacity(0.25).padding(.leading, 14)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private func doneList(now: Date) -> some View {
        if doneItems.isEmpty {
            VStack(spacing: 6) {
                Text("没有已完成的")
                    .font(.system(size: 14, weight: .medium))
                Text("勾选待办后会出现在这里，可随时取消")
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
            .padding(.top, 40)
            Spacer(minLength: 0)
        } else {
            ScrollView(showsIndicators: false) {
                LazyVStack(spacing: 0) {
                    ForEach(doneItems) { item in
                        RowView(item: item, now: now,
                                onToggle: { store.setDone(item.id, done: false) },
                                onArchive: { store.archive(item.id) },
                                onEdit: { onEdit(item) })
                        Divider().opacity(0.25).padding(.leading, 14)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private var archiveList: some View {
        if archivedItems.isEmpty {
            VStack(spacing: 6) {
                Text("没有归档")
                    .font(.system(size: 14, weight: .medium))
                Text("右键待办条目即可归档")
                    .font(.system(size: 11))
                    .foregroundStyle(.secondary)
            }
            .frame(maxWidth: .infinity)
            .padding(.top, 40)
            Spacer(minLength: 0)
        } else {
            ScrollView(showsIndicators: false) {
                LazyVStack(spacing: 0) {
                    ForEach(archivedItems) { item in
                        ArchivedRow(item: item,
                                    onRestore: { store.unarchive(item.id) })
                        Divider().opacity(0.25).padding(.leading, 14)
                    }
                }
            }
        }
    }

    private var footer: some View {
        HStack(spacing: 6) {
            if let err = store.actionError {
                Image(systemName: "exclamationmark.triangle")
                    .font(.system(size: 9))
                Text(err).font(.system(size: 10)).lineLimit(1)
            } else {
                Image(systemName: "clock")
                    .font(.system(size: 9))
                Text(stampText)
                    .font(.system(size: 10))
            }
            Spacer()
            Text(footerCount)
                .font(.system(size: 10))
        }
        .foregroundStyle(.secondary)
        .padding(.horizontal, 16)
        .padding(.vertical, 9)
        .background(Color.primary.opacity(0.03))
    }

    private var sectionTitle: String {
        if showArchive { return "已归档" }
        if showDone { return "已完成" }
        if showEvents { return "活动" }
        if showNotices { return "通知" }
        return "待办"
    }

    private var sectionCount: Int {
        if showArchive { return archivedItems.count }
        if showDone { return doneItems.count }
        if showEvents { return eventItems.count }
        if showNotices { return noticeItems.count }
        return openItems.count
    }

    private var footerCount: String {
        if showArchive { return "\(archivedItems.count) 条已归档" }
        if showDone { return "\(doneItems.count) 条已完成" }
        if showEvents { return "\(eventItems.count) 个活动" }
        if showNotices { return "\(noticeItems.count) 条通知" }
        return "\(openItems.count) 条未完成"
    }

    private var stampText: String {
        guard let raw = store.snapshot?.updated_at, let d = Due.parse(raw) else {
            return "尚未同步"
        }
        let df = DateFormatter()
        df.dateFormat = "HH:mm"
        return "更新于 \(df.string(from: d))"
    }
}

struct RowView: View {
    let item: TodoItem
    let now: Date
    var onToggle: () -> Void = {}
    var onArchive: () -> Void = {}
    var onEdit: () -> Void = {}

    private var phase: String { item.phase ?? "" }
    private var isEvent: Bool { !phase.isEmpty }

    /// 倒计时锚点：事件指向「开始」或「结束」，普通待办指向截止时间
    private var anchorDate: Date? {
        if let a = item.anchor, let d = Due.parse(a) { return d }
        return Due.parse(item.due)
    }

    private var remaining: Double? {
        anchorDate.map { $0.timeIntervalSince(now) }
    }

    private var band: Due.Band { Due.band(remaining) }

    private var tint: Color {
        switch phase {
        case "ended": return .secondary
        case "ongoing": return .accentColor
        case "upcoming": return .orange
        default:
            switch band {
            case .overdue: return .red
            case .today: return .orange
            case .soon: return .yellow
            case .week, .later, .none: return .secondary
            }
        }
    }

    private var timeText: String {
        guard let remaining else { return "无截止时间" }
        switch phase {
        case "ended":
            return "已结束"
        case "ongoing":
            return "进行中 · 剩 \(Self.days(remaining)) 天"
        case "upcoming":
            return "还有 \(Self.days(remaining)) 天开始"
        default:
            let body = Due.human(remaining)
            return remaining < 0 ? "超期 \(body)" : "剩 \(body)"
        }
    }

    /// 向上取整到天，避免「还有 0 天开始」
    private static func days(_ secs: Double) -> Int {
        max(1, Int((secs + 86399) / 86400))
    }

    /// 平台已提交的条目，完成态由平台决定，本地取消勾选会被下一轮刷回
    private var locked: Bool { item.source == "platform" && (item.submitted ?? false) }

    var body: some View {
        HStack(alignment: .top, spacing: 9) {
            Button(action: { if !locked { onToggle() } }) {
                Image(systemName: item.done ? "checkmark.circle.fill" : "circle")
                    .font(.system(size: 14))
                    .foregroundStyle(item.done ? Color.accentColor : tint)
                    .frame(width: 18, height: 18)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help(locked ? "平台显示已提交，如需从待办移除请用「归档」"
                         : (item.done ? "标记为未完成" : "标记为完成"))

            VStack(alignment: .leading, spacing: 3) {
                Text(item.title)
                    .font(.system(size: 12.5, weight: item.source == "manual" ? .medium : .regular))
                    .lineLimit(2)
                    .foregroundStyle(item.done ? Color.secondary : Color.primary)
                HStack(spacing: 6) {
                    if let course = item.course, !course.isEmpty {
                        Text(course)
                            .font(.system(size: 10))
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                    } else {
                        Text(isEvent ? "活动" : "自定义")
                            .font(.system(size: 10))
                            .foregroundStyle(.secondary)
                    }
                    Text(timeText)
                        .font(.system(size: 10, weight: band == .overdue ? .semibold : .regular,
                                      design: .rounded))
                        .foregroundStyle(tint)
                }
                if let note = item.note, !note.isEmpty {
                    Text(note)
                        .font(.system(size: 10))
                        .foregroundStyle(.tertiary)
                        .lineLimit(1)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .contentShape(Rectangle())
        .contextMenu {
            if !locked {
                Button(item.done ? "标记为未完成" : "标记为完成") { onToggle() }
            }
            if item.source == "manual" {
                Button("编辑") { onEdit() }
            }
            Divider()
            Button("归档") { onArchive() }
        }
    }
}

/// 通知一行：标签 + 标题 + 一句「为什么值得看」
struct NoticeRow: View {
    let notice: Notice

    private var tagColor: Color {
        switch notice.tag {
        case "考试": return .red
        case "选课": return .orange
        case "报名", "竞赛": return .purple
        case "评教", "奖助": return .pink
        default: return .secondary
        }
    }

    var body: some View {
        HStack(alignment: .top, spacing: 9) {
            VStack(alignment: .leading, spacing: 3) {
                Text(notice.title)
                    .font(.system(size: 12.5, weight: .medium))
                    .lineLimit(2)
                if let reason = notice.reason, !reason.isEmpty {
                    Text(reason)
                        .font(.system(size: 10))
                        .foregroundStyle(.secondary)
                        .lineLimit(2)
                }
                HStack(spacing: 5) {
                    if let tag = notice.tag, !tag.isEmpty {
                        Text(tag)
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(tagColor)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1)
                            .background(Capsule().fill(tagColor.opacity(0.12)))
                    }
                    Text(notice.date)
                        .font(.system(size: 10))
                        .foregroundStyle(.tertiary)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .contentShape(Rectangle())
        .onTapGesture {
            if let u = URL(string: notice.url) { NSWorkspace.shared.open(u) }
        }
    }
}

struct ArchivedRow: View {
    let item: TodoItem
    var onRestore: () -> Void

    var body: some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(item.title)
                    .font(.system(size: 12))
                    .lineLimit(2)
                    .foregroundStyle(.secondary)
                Text(item.course ?? "自定义")
                    .font(.system(size: 10))
                    .foregroundStyle(.tertiary)
            }
            Spacer(minLength: 0)
            Button(action: onRestore) {
                Text("恢复")
                    .font(.system(size: 11, weight: .medium))
                    .padding(.horizontal, 8)
                    .padding(.vertical, 3)
                    .background(
                        Capsule().fill(Color.accentColor.opacity(0.12))
                    )
                    .foregroundStyle(Color.accentColor)
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
    }
}

/// 活动管理视图里的一行：显示时间区间和阶段，可编辑/归档/删除
struct EventRow: View {
    let item: TodoItem
    let now: Date
    var onEdit: () -> Void = {}
    var onArchive: () -> Void = {}
    var onDelete: () -> Void = {}

    private var phase: String { item.phase ?? "pending" }

    private var daysLeft: Int {
        guard let s = Due.parse(item.anchor)?.timeIntervalSince(now) else { return 0 }
        return max(1, Int((s + 86399) / 86400))
    }

    private var statusText: String {
        switch phase {
        case "upcoming": return "还有 \(daysLeft) 天开始"
        case "ongoing": return "进行中 · 剩 \(daysLeft) 天"
        case "ended": return "已结束"
        default: return "\(daysLeft) 天后开始"
        }
    }

    private var tint: Color {
        switch phase {
        case "upcoming": return .orange
        case "ongoing": return .accentColor
        default: return .secondary
        }
    }

    private var rangeText: String {
        let f = DateFormatter()
        f.dateFormat = "M/d HH:mm"
        f.timeZone = Due.tz
        guard let s = Due.parse(item.start) else { return "" }
        let head = f.string(from: s)
        if let e = Due.parse(item.end) { return "\(head) → \(f.string(from: e))" }
        return head
    }

    var body: some View {
        HStack(alignment: .top, spacing: 9) {
            Circle()
                .fill(tint)
                .frame(width: 7, height: 7)
                .padding(.top, 6)

            VStack(alignment: .leading, spacing: 3) {
                Text(item.title)
                    .font(.system(size: 12.5, weight: .medium))
                    .lineLimit(2)
                HStack(spacing: 6) {
                    Text(rangeText)
                        .font(.system(size: 10))
                        .foregroundStyle(.secondary)
                    Text(statusText)
                        .font(.system(size: 10, weight: .medium, design: .rounded))
                        .foregroundStyle(tint)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 9)
        .contentShape(Rectangle())
        .contextMenu {
            Button("编辑") { onEdit() }
            Divider()
            Button("归档") { onArchive() }
            Button("删除", role: .destructive) { onDelete() }
        }
    }
}

/// 半透明毛玻璃背景
struct VisualEffect: NSViewRepresentable {
    func makeNSView(context: Context) -> NSVisualEffectView {
        let v = NSVisualEffectView()
        v.material = .hudWindow
        v.blendingMode = .behindWindow
        v.state = .active
        return v
    }
    func updateNSView(_ nsView: NSVisualEffectView, context: Context) {}
}

// MARK: - 窗口

// MARK: - 新建 / 编辑窗口

struct NoteEditorView: View {
    @ObservedObject var store: Store
    let original: TodoItem?
    var onClose: () -> Void

    @State private var title: String
    @State private var note: String
    @State private var due: Date
    @State private var isEvent: Bool
    @State private var startDate: Date
    @State private var endDate: Date
    @State private var error: String?

    init(store: Store, item: TodoItem?, onClose: @escaping () -> Void) {
        self.store = store
        self.original = item
        self.onClose = onClose
        _title = State(initialValue: item?.title ?? "")
        _note = State(initialValue: item?.note ?? "")
        _due = State(initialValue: Due.parse(item?.due) ?? Date().addingTimeInterval(86400))
        _isEvent = State(initialValue: item?.start != nil)
        _startDate = State(initialValue: Due.parse(item?.start) ?? Date().addingTimeInterval(86400))
        _endDate = State(initialValue: Due.parse(item?.end) ?? Date().addingTimeInterval(3 * 86400))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 5) {
                Text("标题").font(.system(size: 11)).foregroundStyle(.secondary)
                TextField("要做什么", text: $title)
                    .textFieldStyle(.roundedBorder)
                    .font(.system(size: 14))
            }

            VStack(alignment: .leading, spacing: 5) {
                Text("内容").font(.system(size: 11)).foregroundStyle(.secondary)
                TextEditor(text: $note)
                    .font(.system(size: 13))
                    .frame(minHeight: 130)
                    .padding(4)
                    .background(
                        RoundedRectangle(cornerRadius: 6)
                            .strokeBorder(Color.primary.opacity(0.15), lineWidth: 1)
                    )
            }

            Toggle("多日活动", isOn: $isEvent)
                .toggleStyle(.switch)
                .controlSize(.mini)
                .font(.system(size: 12))

            if isEvent {
                HStack(spacing: 8) {
                    Text("开始").font(.system(size: 11)).foregroundStyle(.secondary)
                    DatePicker("", selection: $startDate,
                               displayedComponents: [.date, .hourAndMinute])
                        .labelsHidden()
                    Spacer()
                }
                HStack(spacing: 8) {
                    Text("结束").font(.system(size: 11)).foregroundStyle(.secondary)
                    DatePicker("", selection: $endDate,
                               displayedComponents: [.date, .hourAndMinute])
                        .labelsHidden()
                    Spacer()
                }
            } else {
                HStack(spacing: 8) {
                    Text("截止").font(.system(size: 11)).foregroundStyle(.secondary)
                    DatePicker("", selection: $due,
                               displayedComponents: [.date, .hourAndMinute])
                        .labelsHidden()
                    Spacer()
                }
            }

            if let error {
                Text(error).font(.system(size: 11)).foregroundStyle(.red)
            }

            Spacer(minLength: 0)

            HStack {
                Spacer()
                Button("取消") { onClose() }
                    .keyboardShortcut(.cancelAction)
                Button(original == nil ? "添加" : "保存") { save() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(title.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
        .padding(20)
        .frame(width: 420, height: 452)
    }

    private func save() {
        let finish: (String?) -> Void = { err in
            if let err { self.error = err } else { onClose() }
        }
        let s: Date? = isEvent ? startDate : nil
        let e: Date? = isEvent ? endDate : nil
        let d = isEvent ? endDate : due
        if let item = original {
            store.updateManual(item.id, title: title, note: note, due: d,
                               start: s, end: e, completion: finish)
        } else {
            store.addManual(title: title, note: note, due: d,
                            start: s, end: e, completion: finish)
        }
    }
}

final class EditorWindowController: NSObject, NSWindowDelegate {
    private var window: NSWindow?
    private let store: Store

    init(store: Store) { self.store = store }

    func show(item: TodoItem?) {
        window?.close()
        let view = NoteEditorView(store: store, item: item) { [weak self] in
            self?.window?.close()
            self?.window = nil
        }
        let w = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 420, height: 452),
            styleMask: [.titled, .closable],
            backing: .buffered,
            defer: false
        )
        w.title = item == nil ? "新建待办" : "编辑待办"
        w.contentView = NSHostingView(rootView: view)
        w.isReleasedWhenClosed = false
        w.delegate = self
        w.center()
        window = w
        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
    }

    func windowWillClose(_ notification: Notification) { window = nil }
}

final class CardPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    var panel: CardPanel!
    let store = Store()
    lazy var editor = EditorWindowController(store: store)

    func applicationDidFinishLaunching(_ notification: Notification) {
        let size = NSSize(width: 340, height: 452)
        panel = CardPanel(
            contentRect: NSRect(origin: .zero, size: size),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        // 桌面层，比桌面图标层高一级：
        // 正好在 Finder 桌面之上（能接收点击），又在所有普通窗口之下（不遮挡）
        // 层级只能二选一：
        //   desktop —— 真贴在桌面上，但第三方窗口在那一层收不到鼠标事件（会被 Finder 桌面截走）
        //   normal  —— 能正常点击，代价是会被其他应用窗口盖住
        // 默认 normal；想试桌面层就设 BUPT_TODO_LEVEL=desktop
        let desktopIcon = Int(CGWindowLevelForKey(.desktopIconWindow))
        if ProcessInfo.processInfo.environment["BUPT_TODO_LEVEL"] == "desktop" {
            panel.level = NSWindow.Level(rawValue: desktopIcon + 1)
        } else {
            panel.level = .normal
        }
        // 输入框需要窗口能拿到键盘焦点，但不激活整个 App
        panel.becomesKeyOnlyIfNeeded = false
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.isMovableByWindowBackground = true
        // 只固定在当前桌面：不加 .fullScreenAuxiliary（会跟随进全屏），
        // 也不加 .canJoinAllSpaces（会把窗口带进全屏空间，表现为浮在全屏应用上）
        panel.collectionBehavior = [.stationary]
        panel.hidesOnDeactivate = false
        panel.contentView = NSHostingView(rootView: CardView(
            store: store,
            onAdd: { [weak self] in self?.editor.show(item: nil) },
            onEdit: { [weak self] item in self?.editor.show(item: item) }
        ))

        if let screen = NSScreen.main {
            let f = screen.visibleFrame
            panel.setFrameOrigin(NSPoint(x: f.maxX - size.width - 28,
                                         y: f.maxY - size.height - 28))
        }
        panel.orderFrontRegardless()
        panel.invalidateShadow()
    }
}

// MARK: - 入口

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.accessory)
app.run()
