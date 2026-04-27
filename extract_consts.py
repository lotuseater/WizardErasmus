import sys

with open('src/team_app/automation_controller_internal.h', 'r', encoding='utf-8') as f:
    text = f.read()

consts = """
constexpr char kContractSchemaName[] = "automation_contract_v1";
constexpr unsigned long long kDefaultBeaconHeartbeatMs = 2000ULL;
constexpr unsigned long long kDefaultBeaconStaleMs = 15000ULL;
constexpr unsigned long long kDefaultBeaconWriteThrottleMs = 750ULL;
constexpr std::size_t kSummaryExcerptMaxChars = 280U;
"""

text = text.replace('namespace team_app::automation_controller_internal {', 'namespace team_app::automation_controller_internal {\n' + consts)

with open('src/team_app/automation_controller_internal.h', 'w', encoding='utf-8') as f:
    f.write(text)

with open('src/team_app/automation_controller.cpp', 'r', encoding='utf-8') as f:
    lines = f.readlines()

output = []
for line in lines:
    if line.startswith('constexpr char kContractSchemaName') or \
       line.startswith('constexpr unsigned long long kDefaultBeaconHeartbeatMs') or \
       line.startswith('constexpr unsigned long long kDefaultBeaconStaleMs') or \
       line.startswith('constexpr unsigned long long kDefaultBeaconWriteThrottleMs') or \
       line.startswith('constexpr std::size_t kSummaryExcerptMaxChars'):
        continue
    output.append(line)

with open('src/team_app/automation_controller.cpp', 'w', encoding='utf-8') as f:
    f.writelines(output)
