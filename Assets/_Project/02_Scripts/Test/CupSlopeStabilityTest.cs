using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEngine;

/// <summary>
/// [테스트 전용] 경사면 위에 컵을 배치하여 물리 안착 판정(θ ≤ 15°)을 확인한다.
/// - 게임 루프(Region 추출, 서버 평가)를 거치지 않고 CupPlacementAnimator만 직접 호출한다.
/// - 경사판은 Default 레이어로 생성되므로 Region 추출 대상(SupportSurface)에 포함되지 않는다.
/// - 테스트가 끝나면 컴포넌트를 끄거나 오브젝트에서 제거한다 (OnDisable에서 경사판 자동 삭제).
///
/// 조작 (Play 모드)
///   1 / 2 / 3 : testAngles[0..2] 각도의 경사판 생성 후 컵 배치
///   R         : 경사판 제거 및 컵 초기화
///   T         : 시험 R7 자동 실행 — sweepAngles의 각 경사에서 sweepRepeats번 배치하고, 각도별 결과표를
///               콘솔에 출력하며 프로젝트 폴더의 slope_test_results.csv에 저장한다.
///               기대값: 경사 ≤ 15°면 안착 성공(θ ≤ 15°), 15°보다 크면 실패로 판정되어야 한다.
/// </summary>
public class CupSlopeStabilityTest : MonoBehaviour
{
    [Header("References")]
    [SerializeField] private CupPlacementAnimator cupAnimator;
    [SerializeField] private GameObject cupObject;            // 기울기 측정용 (CupPlacementAnimator와 같은 컵)
    [SerializeField] private StageUIManager stageUIManager;   // 선택: 결과 팝업까지 확인할 때만 지정

    [Header("Ramp")]
    [Tooltip("경사판 중심 위치 (카메라에 잘 보이고 테이블·장애물과 겹치지 않는 곳으로 조정)")]
    [SerializeField] private Vector3 rampCenter = new Vector3(0f, 0.1f, 0f);
    [SerializeField] private Vector3 rampSize = new Vector3(0.5f, 0.02f, 0.4f);
    [SerializeField] private float[] testAngles = { 10f, 20f, 40f };
    [Tooltip("마찰이 높으면 미끄러지기 전에 넘어진다 (넘어지는 장면 촬영용)")]
    [SerializeField] private float rampFriction = 1.0f;

    [Header("Placement")]
    [SerializeField] private bool showResultPopup = false;

    [Header("Sweep (T key, test R7)")]
    [SerializeField] private float[] sweepAngles = { 0f, 5f, 10f, 14f, 16f, 20f, 30f, 40f };
    [SerializeField] private int sweepRepeats = 3;
    [Tooltip("A placement that never reports back within this time counts as a failure (seconds).")]
    [SerializeField] private float sweepTimeout = 6f;
    [Tooltip("The animator's stability threshold, used only for the expected result in the table.")]
    [SerializeField] private float stableLimitDeg = 15f;

    private bool _sweepRunning;

    private GameObject _ramp;
    private PhysicsMaterial _rampMaterial;

    private void Update()
    {
        if (Input.GetKeyDown(KeyCode.Alpha1)) RunTest(0);
        if (Input.GetKeyDown(KeyCode.Alpha2)) RunTest(1);
        if (Input.GetKeyDown(KeyCode.Alpha3)) RunTest(2);
        if (Input.GetKeyDown(KeyCode.R) && _ramp != null && !_sweepRunning) ResetTest();   // only while a slope test is running (R is also the game's retry key)
        if (Input.GetKeyDown(KeyCode.T) && !_sweepRunning) StartCoroutine(RunSweep());
    }

    public void RunTest(int index)
    {
        if (testAngles == null || index < 0 || index >= testAngles.Length)
            return;
        PlaceOnSlope(testAngles[index], null);
    }

    // Builds the ramp at the given angle and places the cup on it; onDone(isStable, theta) when the animator reports back.
    private void PlaceOnSlope(float angle, System.Action<bool, float> onDone)
    {
        if (cupAnimator == null || cupObject == null)
        {
            Debug.LogError("[SlopeTest] cupAnimator 또는 cupObject가 지정되지 않았습니다.");
            return;
        }

        cupAnimator.ResetCup();
        BuildRamp(angle);

        // 경사면 위 실제 표면 좌표를 레이캐스트로 구한다
        Physics.SyncTransforms();
        Vector3 origin = rampCenter + Vector3.up * 1.0f;
        RaycastHit[] hits = Physics.RaycastAll(origin, Vector3.down, 2.0f);
        Vector3 surface = rampCenter;
        foreach (var h in hits)
        {
            if (h.collider != null && h.collider.gameObject == _ramp)
            {
                surface = h.point;
                break;
            }
        }

        // The target is the surface point itself: the animator aligns the cup's base with the slope and lowers it to contact.
        Vector3 target = surface;
        Debug.Log($"[SlopeTest] 경사 {angle:F0}° 테스트 시작 (target = {target})");

        cupAnimator.AnimatePlacement(target, isStable =>
        {
            float theta = Vector3.Angle(cupObject.transform.up, Vector3.up);
            Debug.Log($"[SlopeTest] 경사 {angle:F0}° → 컵 기울기 θ = {theta:F1}° | isStable = {isStable}");
            onDone?.Invoke(isStable, theta);

            if (showResultPopup && stageUIManager != null)
            {
                string reason = $"• 경사면 테스트: 경사 {angle:F0}°\n• 측정 기울기: θ = {theta:F1}°\n• 판정: {(isStable ? "안착 성공 (θ ≤ 15°)" : "안착 실패 (θ > 15°)")}";
                stageUIManager.ShowResultPopup(true, isStable ? 3 : 0, 0f, isStable, reason);
            }
        });
    }

    // Test R7: every sweep angle × sweepRepeats placements, then a per-angle table (console + CSV in the project folder).
    private IEnumerator RunSweep()
    {
        if (cupAnimator == null || cupObject == null || sweepAngles == null || sweepAngles.Length == 0)
            yield break;

        _sweepRunning = true;
        var rows = new List<string> { "angle_deg,trial,theta_deg,is_stable,expected_stable,match" };
        var summary = new StringBuilder("[SlopeTest] 시험 R7 결과 (경사 / 성공 판정 수 / θ 평균·최소·최대 / 기대 / 일치)\n");
        int total = 0, matched = 0;

        foreach (float angle in sweepAngles)
        {
            bool expected = angle <= stableLimitDeg;
            int stableCount = 0, matchCount = 0;
            float sum = 0f, min = float.MaxValue, max = float.MinValue;

            for (int trial = 1; trial <= Mathf.Max(1, sweepRepeats); trial++)
            {
                bool done = false, stable = false;
                float theta = 0f;
                PlaceOnSlope(angle, (s, th) => { stable = s; theta = th; done = true; });

                float waited = 0f;
                while (!done && waited < sweepTimeout)
                {
                    waited += Time.deltaTime;
                    yield return null;
                }
                if (!done)
                {
                    theta = Vector3.Angle(cupObject.transform.up, Vector3.up);
                    stable = false;
                    Debug.LogWarning($"[SlopeTest] 경사 {angle:F0}° {trial}회: 시간 초과 (실패로 기록)");
                }

                bool match = stable == expected;
                if (stable) stableCount++;
                if (match) matchCount++;
                sum += theta;
                min = Mathf.Min(min, theta);
                max = Mathf.Max(max, theta);
                total++;
                if (match) matched++;
                rows.Add($"{angle:F0},{trial},{theta:F2},{stable},{expected},{match}");

                ResetTest();
                yield return new WaitForSeconds(0.3f);
            }

            int n = Mathf.Max(1, sweepRepeats);
            summary.AppendLine($"  경사 {angle,4:F0}° | 성공 {stableCount}/{n} | θ {sum / n:F1}° ({min:F1}~{max:F1}) | 기대 {(expected ? "성공" : "실패")} | 일치 {matchCount}/{n}");
        }

        summary.AppendLine($"  판정 일치: {matched}/{total}");
        Debug.Log(summary.ToString());

        try
        {
            string path = Path.Combine(Path.GetDirectoryName(Application.dataPath), "slope_test_results.csv");
            File.WriteAllLines(path, rows, new UTF8Encoding(false));
            Debug.Log($"[SlopeTest] CSV 저장: {path}");
        }
        catch (IOException e)
        {
            Debug.LogWarning($"[SlopeTest] CSV 저장 실패: {e.Message}");
        }

        _sweepRunning = false;
    }

    private void BuildRamp(float angle)
    {
        if (_ramp == null)
        {
            _ramp = GameObject.CreatePrimitive(PrimitiveType.Cube);
            _ramp.name = "TEST_SlopeRamp";
            _rampMaterial = new PhysicsMaterial("TEST_RampFriction")
            {
                staticFriction = rampFriction,
                dynamicFriction = rampFriction,
                frictionCombine = PhysicsMaterialCombine.Maximum
            };
            _ramp.GetComponent<Collider>().material = _rampMaterial;
        }

        _ramp.transform.position = rampCenter;
        _ramp.transform.localScale = rampSize;
        _ramp.transform.rotation = Quaternion.Euler(0f, 0f, angle);
    }

    public void ResetTest()
    {
        if (cupAnimator != null)
            cupAnimator.ResetCup();
        if (_ramp != null)
            Destroy(_ramp);
        _ramp = null;
    }

    private void OnDisable()
    {
        if (_ramp != null)
            Destroy(_ramp);
        _ramp = null;
    }

    private void OnDrawGizmosSelected()
    {
        Gizmos.color = Color.yellow;
        Gizmos.DrawWireCube(rampCenter, rampSize);
    }
}
