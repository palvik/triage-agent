// fec249424: a null transformer / webhook parameter. Run with a WireMock jar on the class path:
//   jshell --feedback silent --class-path <wiremock jar> playground\null-parameter.jsh
// The fixed jar accepts null in all three calls; the buggy one throws (Map.of rejects null values).
import com.github.tomakehurst.wiremock.common.Json;
import com.github.tomakehurst.wiremock.extension.Parameters;
import org.wiremock.webhooks.WebhookDefinition;
import static com.github.tomakehurst.wiremock.client.WireMock.aResponse;

void check(String call, Runnable r) {
    try {
        r.run();
        System.out.println("  ok      " + call);
    } catch (Throwable t) {
        System.out.println("  THROWS  " + call + "  ->  " + t.getClass().getSimpleName());
    }
}

check("Parameters.one(\"key\", null)", () -> Parameters.one("key", null));
check("aResponse().withTransformerParameter(\"key\", null)", () -> aResponse().withTransformerParameter("key", null));
check("Json.read(webhook JSON with \"extra\": null)", () -> Json.read(
        "{\"url\": \"http://localhost/sink\", \"method\": \"POST\", \"extra\": null}", WebhookDefinition.class));
/exit
