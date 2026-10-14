import SwiftUI
import AppKit

struct GachaPage: View {
    @EnvironmentObject var model: AppModel
    @State private var uid = ""
    @State private var link = ""
    @State private var search = ""
    @State private var pool = "all"
    @State private var star = "all"
    @State private var full = false
    @State private var showGuide = false
    @State private var view: Object = [:]
    @State private var page = 1
    func params() -> Object { ["uid": uid, "pool": pool, "star": star, "search": search, "page": page] }
    func load() { model.perform("gacha_view", params()) { view = $0 as? Object ?? [:]; uid = view.text("uid") } }
    func received(_ result: Any) { let value = result as? Object ?? [:]; pool = "all"; star = "all"; search = ""; page = 1; view = value.object("view"); uid = view.text("uid") }
    var body: some View {
        Card("抽卡记录与统计") {
            HStack {
                Picker("账号", selection: $uid) { Text("选择 UID").tag(""); ForEach(view.rows("accounts").indices, id: \.self) { i in let row = view.rows("accounts")[i]; Text(row.text("label", row.text("uid"))).tag(row.text("uid")) } }
                Button("读取角色") { model.performSequence([("roles_refresh", [:]), ("gacha_view", params())], then: { view = $0 as? Object ?? [:]; uid = view.text("uid") }) }.disabled(!model.loggedIn)
                Button("从登录账号获取") { model.perform("gacha_fetch", ["uid": uid, "source": "account", "full": full], then: received) }.buttonStyle(.borderedProminent).disabled(!(view.rows("accounts").first(where: { $0.text("uid") == uid })?.flag("can_fetch") ?? false))
                Toggle("完整拉取", isOn: $full)
            }
            HStack { SecureField("粘贴祈愿历史链接", text: $link); Button("粘贴祈愿链接") { model.perform("gacha_fetch", ["uid": "", "source": "link", "link": link, "full": full]) { received($0); link = "" } } }
            ActionFlow {
                Button("使用说明") { showGuide = true }
                Button("从游戏缓存获取") { }.disabled(true).help("Windows 专用，macOS 请使用账号或链接获取")
                Button("导入记录") { if let path = chooseFiles(["json"]).first { model.perform("gacha_import", ["path": path], then: received) } }
                Button("导出 UIGF") { if let path = saveFile("祈愿记录.json", extensions: ["json"]) { model.perform("gacha_export", ["uid": uid, "path": path]) } }.disabled(uid.isEmpty || (view["total"] as? Int ?? 0) == 0)
                Text("macOS 无本机 Windows 游戏缓存，请使用账号或链接获取。").font(.caption).foregroundStyle(.secondary)
            }
        }
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 170))], spacing: 12) {
            ForEach(view.rows("summary").indices, id: \.self) { i in let row = view.rows("summary")[i]
                Card(row.text("name")) { Text(row.text("total", "0")).font(.largeTitle.bold()); Text("五星 \(row.text("five")) · 四星 \(row.text("four"))"); Text("五星后已抽 \(row.text("since_five"))").font(.caption) }
            }
        }
        Card("祈愿历史") {
            HStack {
                Picker("卡池", selection: $pool) { Text("全部").tag("all"); Text("角色活动").tag("301"); Text("武器活动").tag("302"); Text("集录").tag("500"); Text("常驻").tag("200"); Text("新手").tag("100") }
                Picker("星级", selection: $star) { Text("全部").tag("all"); Text("五星").tag("5"); Text("四星").tag("4"); Text("三星").tag("3"); Text("星级未知").tag("") }
                TextField("物品名称", text: $search)
                Button("筛选") { page = 1; load() }
            }
            ForEach(view.rows("rows").indices, id: \.self) { i in let row = view.rows("rows")[i]
                HStack { Text(row.text("time")).frame(width: 155, alignment: .leading); Text(row.text("display_name")).bold().foregroundStyle(row.text("rank_type") == "5" ? .orange : row.text("rank_type") == "4" ? .purple : .primary); Spacer(); Text(row.text("star_label")); Text(row.text("pool_name")).frame(width: 140); Text(row.text("interval")).frame(width: 50) }.font(.callout)
                Divider()
            }
            HStack { Text("共 \(view.text("filtered_total", "0")) 条 · 第 \(view.text("page", "1"))/\(view.text("pages", "1")) 页"); Spacer(); Button("上一页") { page = max(1, page - 1); load() }.disabled(page <= 1); Button("下一页") { page += 1; load() }.disabled(page >= (view["pages"] as? Int ?? 1)) }
        }
        .onAppear { load() }
        .onChange(of: uid) { if !model.busy { page = 1; load() } }
        .onChange(of: pool) { if !model.busy { page = 1; load() } }
        .onChange(of: star) { if !model.busy { page = 1; load() } }
        .sheet(isPresented: $showGuide) {
            VStack(alignment: .leading, spacing: 16) {
                Text("抽卡记录使用说明").font(.title2.bold())
                Text("登录并读取角色后，从登录账号获取；也可以粘贴游戏内的官方祈愿历史链接。记录按 UID 和编号合并，重复记录不增加次数。")
                Text("完整拉取只读取接口仍提供的历史。旧记录请保留 UIGF 备份；macOS 没有 Windows 本机游戏缓存读取。")
                Button("关闭") { showGuide = false }
            }.padding(24).frame(width: 520)
        }
    }
}
struct PanelPage: View {
    @EnvironmentObject var model: AppModel
    @State private var uid = ""
    @State private var source = "enka"
    @State private var character = ""
    @State private var strategy = "自动"
    @State private var image = ""
    @State private var view: Object = [:]
    @State private var weights: Object = [:]
    @State private var weightText: [String: String] = [:]
    @State private var showWeights = false
    @State private var weightSource = "自定义"
    @State private var login = false
    @State private var verification: Object = [:]
    func params() -> Object { ["uid": uid, "source": source, "character": character, "strategy": strategy] }
    func received(_ result: Any) { view = result as? Object ?? [:]; view["ui_source"] = source; view["ui_uid"] = uid; character = view.rows("characters").first?.text("id") ?? ""; image = "" }
    var body: some View {
        Card("角色面板与圣遗物评分") {
            Text("评分是养成参考；请在游戏中开启展柜角色详情。").foregroundStyle(.secondary)
            HStack { TextField("UID", text: $uid).frame(width: 180); RolePicker(uid: $uid); Button("读取角色") { model.perform("roles_refresh") }.disabled(!model.loggedIn) }
            ActionFlow {
                Picker("来源", selection: $source) { Text("公开角色展柜").tag("enka"); Text("米游社全部角色").tag("miyoushe") }.frame(width: 300)
                Button("读取缓存") { model.perform("panel_view", params(), then: received) }
                Button("更新展柜") { source = "enka"; model.perform("panel_fetch", ["uid": uid], then: received) }.buttonStyle(.borderedProminent).disabled(uid.isEmpty)
                Button("米游社全部角色") { source = "miyoushe"; model.perform("panel_owned_fetch", ["uid": uid], then: received) }.disabled(!model.loggedIn || !model.roles.contains(where: { $0.text("uid") == uid }))
            }
            if source == "miyoushe" {
                ActionFlow {
                    Button("授权完整角色查询") { login = true }.disabled(!model.loggedIn || !model.roles.contains(where: { $0.text("uid") == uid }))
                    Button("验证米游社查询") { model.perform("panel_owned_verify_start", params()) { verification = $0 as? Object ?? [:]; openVerification(verification) } }.disabled(!model.loggedIn || !model.roles.contains(where: { $0.text("uid") == uid }))
                    if !verification.isEmpty { Button("核对验证结果") { model.perform("panel_owned_verify_status", ["uid": uid, "nonce": verification.text("nonce")]) { model.notice = ($0 as? Object)?.text("status") ?? "" } }; Button("取消验证") { model.perform("panel_owned_verify_cancel") { _ in verification = [:] } } }
                }
            }
            HStack {
                Picker("角色", selection: $character) { Text("选择角色").tag(""); ForEach(view.rows("characters").indices, id: \.self) { i in let row = view.rows("characters")[i]; Text(row.text("name")).tag(row.text("id")) } }
                Picker("评分方案", selection: $strategy) { Text("自动").tag("自动"); ForEach(view.strings("strategies").filter { $0 != "自动" }, id: \.self) { Text($0).tag($0) } }
                Button("生成评分图片") { model.perform("panel_render", params().merging(["network": true]) { _, new in new }) { image = ($0 as? Object)?.text("image") ?? "" } }.disabled(character.isEmpty)
                Button("保存图片") { if let path = saveFile("角色面板.png", extensions: ["png", "jpg"]) { model.perform("panel_export", params().merging(["path": path]) { _, new in new }) } }.disabled(image.isEmpty)
            }
            ActionFlow { Button("更新角色资料") { model.perform("panel_metadata_refresh") }; Button("调整角色权重") { model.perform("panel_weights_view", params()) { weights = $0 as? Object ?? [:]; weightText = weights.object("weights").mapValues { String(describing: $0) }; weightSource = weights.text("rule").hasPrefix("提瓦特小助手（手动录入）") ? "提瓦特小助手" : weights.text("rule").hasPrefix("养成参考") ? "养成参考" : "自定义"; showWeights = true } }.disabled(character.isEmpty) }
            Text(view.text("fetched_at")).font(.caption).foregroundStyle(.secondary)
        }
        Card("") { Picture(path: image) }
        .onChange(of: source) { if view.text("ui_source") != source { view = [:]; character = ""; image = "" } }
        .onChange(of: uid) { if view.text("ui_uid") != uid { view = [:]; character = ""; image = "" } }
        .sheet(isPresented: $login) { LoginSheet(ownedUID: uid).environmentObject(model).interactiveDismissDisabled() }
        .sheet(isPresented: $showWeights) {
            VStack(alignment: .leading, spacing: 14) {
                Text("\(weights.text("name")) · 角色权重").font(.title2.bold())
                Text(weights.text("rule")).foregroundStyle(.secondary)
                Picker("权重来源", selection: $weightSource) { ForEach(["提瓦特小助手", "养成参考", "自定义"], id: \.self) { Text($0).tag($0) } }
                ForEach(weightText.keys.sorted(), id: \.self) { key in HStack { Text(["hp": "生命", "atk": "攻击", "def": "防御", "cpct": "暴击", "cdmg": "暴伤", "mastery": "精通", "recharge": "充能"][key] ?? key); TextField("权重（%）", text: Binding(get: { weightText[key] ?? "0" }, set: { weightText[key] = $0 })) } }
                HStack {
                    Button("保存权重") {
                        var values: Object = [:]
                        for (key, text) in weightText { guard let value = Double(text), value.isFinite, (0...200).contains(value) else { model.error = "请填写 0 至 200 之间的权重百分比。"; return }; values[key] = value }
                        model.perform("panel_weights_save", ["uid": uid, "panel_source": source, "character": character, "weights": values, "source": weightSource]) { _ in showWeights = false; image = "" }
                    }.disabled(model.busy)
                    Button("恢复默认") { model.perform("panel_weights_save", ["uid": uid, "panel_source": source, "character": character, "reset": true]) { _ in showWeights = false; image = "" } }.disabled(model.busy)
                    Button("取消") { showWeights = false }.disabled(model.busy)
                }
            }.padding(24).frame(width: 460).interactiveDismissDisabled(model.busy)
        }
    }
}
func openVerification(_ value: Object) {
    for key in ["url", "verification_url", "browser_url"] {
        if let url = URL(string: value.text(key)), ["http", "https"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url); return }
    }
}
struct BattlesPage: View {
    @EnvironmentObject var model: AppModel
    @State private var uid = ""
    @State private var kind = "onslaught"
    @State private var phase = "current"
    @State private var mode = "single"
    @State private var image = ""
    @State private var verification: Object = [:]
    @State private var showVerification = false
    func params() -> Object { ["uid": uid, "kind": kind, "phase": phase, "mode": mode] }
    var body: some View {
        Card("战绩图片") {
            HStack { RolePicker(uid: $uid); Button("读取角色") { model.perform("roles_refresh") }.disabled(!model.loggedIn) }
            HStack {
                Picker("战绩", selection: $kind) { Text("幽境危战").tag("onslaught"); Text("幻想真境剧诗").tag("theater") }
                Picker("期数", selection: $phase) { Text("本期").tag("current"); Text("上期").tag("previous") }
                if kind == "onslaught" { Picker("模式", selection: $mode) { Text("单人").tag("single"); Text("联机").tag("mp") } }
            }
            ActionFlow {
                Button("读取缓存") { model.perform("battle_view", params()) { image = ($0 as? Object)?.text("image") ?? "" } }
                Button("获取战绩图片") { model.perform("battle_fetch", params()) { image = ($0 as? Object)?.text("image") ?? "" } }.buttonStyle(.borderedProminent).disabled(!model.loggedIn || uid.isEmpty)
                Button("保存图片") { if let path = saveFile("战绩.png", extensions: ["png", "jpg"]) { model.perform("battle_export", params().merging(["path": path]) { _, new in new }) } }.disabled(image.isEmpty)
                Button("验证本次查询") { model.perform("battle_verify_start", params()) { verification = $0 as? Object ?? [:]; showVerification = true } }.disabled(!model.loggedIn || uid.isEmpty)
            }
            Text("深境螺旋暂时禁用。").font(.caption).foregroundStyle(.secondary)
        }
        Card("") { Picture(path: image) }
        .onChange(of: uid) { image = "" }
        .onChange(of: kind) { image = "" }
        .onChange(of: phase) { image = "" }
        .onChange(of: mode) { image = "" }
        .sheet(isPresented: $showVerification) { BattleVerificationSheet(challenge: verification).environmentObject(model) }
    }
}
