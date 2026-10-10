import SwiftUI
import AppKit

struct CardsPage: View {
    @EnvironmentObject var model: AppModel
    @State private var verified = false
    @State private var full = false
    @State private var writeUID = false
    @State private var selectedCard = ""
    @State private var quantity = ""
    @State private var newHeader = ""
    @State private var headerColumn = ""
    @State private var targets: [Object] = []
    var options: Object { ["verified": verified, "full": full, "write_uid": writeUID] }
    var body: some View {
        Card("圣牌管理") {
            Text(model.state.text("book", "请选择表格")).font(.caption).textSelection(.enabled)
            HStack {
                Button("打开本地表格") { if let path = chooseFiles(["xlsx"]).first { model.perform("open_book", ["path": path]) } }
                Picker("工作表", selection: Binding(get: { model.state.text("sheet") }, set: { model.perform("context", ["sheet": $0]) })) { ForEach(model.state.strings("sheets"), id: \.self) { Text($0).tag($0) } }
                Picker("角色列", selection: Binding(get: { model.state.text("role") }, set: { model.perform("context", ["role": $0]) })) { ForEach(model.state.strings("headers"), id: \.self) { Text($0).tag($0) } }
            }
            DisclosureGroup("新增列名") {
                HStack {
                    TextField("新列名", text: $newHeader)
                    Button("读取空列") { model.perform("header_targets") { targets = $0 as? [Object] ?? []; headerColumn = targets.first?.text("column") ?? "" } }
                    Picker("目标列", selection: $headerColumn) { ForEach(targets.indices, id: \.self) { i in Text(targets[i].text("title", targets[i].text("column"))).tag(targets[i].text("column")) } }
                    Button("添加列名") { model.perform("header_add", ["name": newHeader, "column": headerColumn]) }.disabled(headerColumn.isEmpty || newHeader.isEmpty)
                }
            }
            HStack { Button("添加截图") { let files = chooseFiles(["png", "jpg", "jpeg", "bmp", "webp"], multiple: true); if !files.isEmpty { model.perform("image_add", ["paths": files]) } }; Button("识别图片") { model.perform("recognize") }.buttonStyle(.borderedProminent).disabled(model.state.rows("images").isEmpty); Text("选择每张图左上第一张圣牌，再识别与核对。").foregroundStyle(.secondary).font(.caption) }
        }
        if !model.state.rows("images").isEmpty {
            Card("待识别图片") {
                ForEach(model.state.rows("images").indices, id: \.self) { i in let row = model.state.rows("images")[i]
                    HStack { Picture(path: row.text("path")).frame(width: 90, height: 90); Text(URL(fileURLWithPath: row.text("path")).lastPathComponent); Spacer(); Picker("起始圣牌", selection: Binding(get: { row.text("start") }, set: { model.perform("image_start", ["index": i, "start": $0]) })) { ForEach(model.cards, id: \.self) { Text($0).tag($0) } }.frame(width: 200); Button("移除") { model.perform("image_remove", ["index": i]) } }
                }
            }
        }
        Card("数量核对") {
            HStack { Text("应用").frame(width: 50); Text("圣牌").frame(width: 110); Text("原数量").frame(width: 70); Text("新数量").frame(width: 70); Text("识别说明"); Spacer() }.foregroundStyle(.secondary)
            ForEach(model.state.rows("rows").indices, id: \.self) { i in let row = model.state.rows("rows")[i]
                HStack {
                    Toggle("", isOn: Binding(get: { row.flag("apply") }, set: { model.perform("row_toggle", ["name": row.text("name"), "apply": $0]) })).labelsHidden().frame(width: 50).disabled(row["new"] == nil || row["new"] is NSNull)
                    Button(row.text("name")) { selectedCard = row.text("name"); quantity = row.text("new") }.buttonStyle(.plain).frame(width: 110)
                    Text(row.text("old")).frame(width: 70); Text(row.text("new")).frame(width: 70); Text(row.text("note")).font(.caption).foregroundStyle(.secondary); Spacer()
                }
                Divider()
            }
            HStack { Picker("圣牌", selection: $selectedCard) { Text("选择圣牌").tag(""); ForEach(model.cards, id: \.self) { Text($0).tag($0) } }; TextField("数量（留空未拥有）", text: $quantity).frame(width: 160); Button("应用数量") { model.perform("row_edit", ["name": selectedCard, "quantity": quantity]) }.disabled(selectedCard.isEmpty); Button("保留原值") { model.perform("row_toggle", ["name": selectedCard, "apply": false]) }.disabled(selectedCard.isEmpty) }
            Text("UID：\(model.state.text("uid", "未识别"))").foregroundStyle(model.state.flag("uid_conflict") ? .red : .secondary)
            ForEach(model.state.strings("warnings"), id: \.self) { Text($0).foregroundStyle(.orange) }
        }
        Card("保存核对结果") {
            Toggle("已核对角色、圣牌顺序和数量", isOn: $verified)
            HStack { Toggle("完整库存（22种均已核对）", isOn: $full); Toggle("回写 UID 到所选列", isOn: $writeUID) }
            if model.state.flag("online") { Text("请在腾讯文档页面预览当前替换结果，再确认提交。").foregroundStyle(.secondary) }
            else { HStack { Button("替换并保存") { model.perform("save_local", options) }.buttonStyle(.borderedProminent).disabled(!verified); Button("另存表格") { if let path = saveFile("圣牌.xlsx", extensions: ["xlsx"]) { model.perform("save_local", options.merging(["destination": path]) { _, new in new }) } }.disabled(!verified) } }
        }
    }
}
struct RecognitionPage: View {
    @EnvironmentObject var model: AppModel
    @State private var path = ""
    @State private var role = ""
    @State private var start = "魔法师"
    @State private var result: Object = [:]
    var body: some View {
        Card("识图测试") {
            Text("测试不会写入表格。").foregroundStyle(.secondary)
            HStack { Button("上传测试图片") { path = chooseFiles(["png", "jpg", "jpeg", "webp"]).first ?? path }; TextField("核对角色 / 列名", text: $role); Picker("起始圣牌", selection: $start) { ForEach(model.cards, id: \.self) { Text($0).tag($0) } }; Button("开始测试") { model.perform("test_recognize", ["path": path, "role": role, "start": start]) { result = $0 as? Object ?? [:] } }.buttonStyle(.borderedProminent).disabled(path.isEmpty) }
        }
        HStack(alignment: .top, spacing: 18) {
            Card("") { Picture(path: path).frame(maxWidth: 350) }
            Card("测试结果") {
                Text("UID：\(result.text("uid")) · \(result.text("role_check"))")
                ForEach(result.rows("rows").indices, id: \.self) { i in let row = result.rows("rows")[i]; HStack { Text(row.text("name")).frame(width: 75); Text(row.text("status")).frame(width: 60); Text(row.text("quantity")).frame(width: 35); Text(row.text("note")).font(.caption).foregroundStyle(.secondary); Spacer() }; Divider() }
                ForEach(result.strings("warnings"), id: \.self) { Text($0).foregroundStyle(.orange) }
            }
        }
    }
}
struct TencentPage: View {
    @EnvironmentObject var model: AppModel
    @State private var client = ""
    @State private var openID = ""
    @State private var token = ""
    @State private var link = ""
    @State private var sheet = ""
    @State private var remember = true
    @State private var verified = false
    @State private var full = false
    @State private var writeUID = false
    @State private var confirm = false
    @State private var preview: Object = [:]
    var body: some View {
        Card("腾讯文档 · 账号授权") {
            HStack { TextField("Client ID", text: $client); TextField("Open ID", text: $openID) }
            SecureField("Access Token（留空保留已保存授权）", text: $token)
            Toggle("在本机加密保存授权", isOn: $remember)
            TextField("普通在线表格链接", text: $link)
            HStack { Button("连接并获取工作表") { model.perform("qq_connect", ["client_id": client, "open_id": openID, "access_token": token, "link": link, "remember": remember]) { _ in token = ""; preview = [:] } }.buttonStyle(.borderedProminent); Button("清除授权") { model.perform("qq_forget") { _ in preview = [:]; token = "" } } }
            HStack { Picker("工作表", selection: $sheet) { Text("选择工作表").tag(""); ForEach(model.state.object("qq").strings("sheets"), id: \.self) { Text($0).tag($0) } }; Button("读取为当前表格") { model.perform("qq_load", ["sheet": sheet]) { _ in preview = [:] } }.disabled(sheet.isEmpty) }
        }
        Card("在线保存") {
            Text("在圣牌管理完成识别与数量核对后，返回此页预览。种类公式保持原内容。").foregroundStyle(.secondary)
            Toggle("已核对角色、圣牌顺序和数量", isOn: $verified)
            HStack { Toggle("完整库存", isOn: $full); Toggle("回写 UID", isOn: $writeUID) }
            HStack {
                Button("预览当前替换结果") { model.perform("online_preview", ["verified": verified, "full": full, "write_uid": writeUID]) { preview = $0 as? Object ?? [:]; confirm = true } }.buttonStyle(.borderedProminent).disabled(!verified)
                Button("核对上次保存") { model.perform("recheck") }
                Button("复制种类公式") { model.perform("total_formula") { let value = $0 as? Object ?? [:]; NSPasteboard.general.clearContents(); NSPasteboard.general.setString(value.text("formula"), forType: .string) } }
            }
        }
        .onAppear { let value = model.state.object("qq"); client = value.text("client_id"); openID = value.text("open_id"); link = value.text("link") }
        .sheet(isPresented: $confirm) {
            VStack(alignment: .leading, spacing: 18) {
                Text("确认覆盖 \(preview.text("sheet")) · \(preview.text("role"))").font(.title2.bold())
                ScrollView { ForEach(preview.rows("plan").indices, id: \.self) { i in let row = preview.rows("plan")[i]; Text(row.keys.sorted().map { "\($0)：\(row.text($0))" }.joined(separator: " · ")).frame(maxWidth: .infinity, alignment: .leading).padding(6) } }.frame(maxHeight: 380)
                HStack { Button("确认提交") { model.perform("online_save", ["token": preview.text("token")]) { _ in preview = [:]; confirm = false } }.disabled(model.busy); Button("取消") { confirm = false }.disabled(model.busy) }
            }.padding(24).frame(width: 620)
        }
    }
}
