import SwiftUI

/// Thin neon progress bar (0...1).
struct NeonProgressBar: View {
    let progress: Double
    var color: Color = Neon.cyan
    var height: CGFloat = 6

    var body: some View {
        GeometryReader { geo in
            ZStack(alignment: .leading) {
                Rectangle().fill(Neon.line)
                Rectangle()
                    .fill(color)
                    .frame(width: geo.size.width * min(1, max(0, progress)))
                    .shadow(color: color.opacity(0.7), radius: 4)
            }
        }
        .frame(height: height)
        .accessibilityElement()
        .accessibilityValue("\(Int((min(1, max(0, progress)) * 100).rounded())) percent")
    }
}

/// A goal with its progress bar (web: goal-progress.svelte).
struct GoalProgressRow: View {
    let goal: Goal
    var compact = false
    var onDelete: ((Goal) -> Void)?

    private var percent: Int { Int((min(1, max(0, goal.progress)) * 100).rounded()) }

    var body: some View {
        VStack(alignment: .leading, spacing: compact ? 5 : 7) {
            HStack(alignment: .top, spacing: 8) {
                Text(goal.title.uppercased())
                    .font(Neon.head(compact ? 14 : 15, .bold, relativeTo: .body))
                    .foregroundStyle(goal.achieved ? Neon.yellow : Neon.white)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 4)
                NeonTag(text: ProgressFormat.categoryLabel(goal.category), style: goal.isCustom ? .pink : .plain)
                if let onDelete, goal.customGoalId != nil {
                    Button {
                        onDelete(goal)
                    } label: {
                        Text("✕").font(Neon.mono(14)).foregroundStyle(Neon.muted)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Remove goal")
                }
            }
            NeonProgressBar(progress: goal.progress, color: goal.achieved ? Neon.yellow : Neon.cyan)
            HStack {
                if goal.achieved {
                    Text("ACHIEVED \(ProgressFormat.shortDate(goal.achievedAt).uppercased())")
                } else {
                    Text(ProgressFormat.goalCurrent(goal).uppercased())
                    Spacer()
                    Text("\(ProgressFormat.goalRemaining(goal).uppercased()) · \(percent)%")
                }
            }
            .font(Neon.mono(11, relativeTo: .caption))
            .foregroundStyle(Neon.muted)
            if let note = goal.note, !compact, !note.isEmpty {
                Text("“\(note)”")
                    .font(Neon.mono(12, relativeTo: .caption))
                    .foregroundStyle(Neon.pink)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, compact ? 8 : 10)
        .background(Neon.ink2, in: Rectangle())
        .overlay(Rectangle().strokeBorder(goal.achieved ? Neon.yellow.opacity(0.5) : Neon.line, lineWidth: 1))
    }
}

/// One PR / milestone / goal (web: achievement-list.svelte).
struct AchievementRow: View {
    let icon: String
    let title: String
    let detail: String?
    var date: String?
    var compact = false

    init(_ achievement: Achievement, compact: Bool = false, showDate: Bool = false) {
        icon = ProgressFormat.icon(achievement.kind)
        title = achievement.title
        detail = compact ? nil : achievement.detail
        date = showDate ? ProgressFormat.shortDate(achievement.achievedAt) : nil
        self.compact = compact
    }

    init(_ win: LiveWin) {
        icon = win.icon
        title = win.title
        detail = win.detail
    }

    var body: some View {
        HStack(alignment: .center, spacing: 10) {
            Text(icon).font(.system(size: compact ? 15 : 20))
            VStack(alignment: .leading, spacing: 2) {
                Text(title.uppercased())
                    .font(Neon.head(compact ? 13 : 15, .bold, relativeTo: .body))
                    .foregroundStyle(Neon.white)
                    .fixedSize(horizontal: false, vertical: true)
                if let detail, !detail.isEmpty {
                    Text(detail)
                        .font(Neon.mono(12, relativeTo: .caption))
                        .foregroundStyle(Neon.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
            if let date {
                Text(date.uppercased())
                    .font(Neon.mono(11, relativeTo: .caption))
                    .foregroundStyle(Neon.muted)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, compact ? 5 : 8)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Neon.ink2, in: Rectangle())
        .overlay(alignment: .leading) { Rectangle().fill(Neon.pink).frame(width: 2) }
    }
}
