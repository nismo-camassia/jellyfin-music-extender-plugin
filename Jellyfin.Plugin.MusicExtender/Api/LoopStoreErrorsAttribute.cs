using System;
using System.Data.Common;
using Jellyfin.Plugin.MusicExtender.Storage;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Mvc;
using Microsoft.AspNetCore.Mvc.Filters;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;

namespace Jellyfin.Plugin.MusicExtender.Api;

/// <summary>
/// Answers 503 with the reason when the loop database cannot be used.
/// </summary>
[AttributeUsage(AttributeTargets.Class)]
public sealed class LoopStoreErrorsAttribute : ExceptionFilterAttribute
{
    /// <inheritdoc />
    public override void OnException(ExceptionContext context)
    {
        ArgumentNullException.ThrowIfNull(context);
        if (context.Exception is DbException)
        {
            context.HttpContext.RequestServices.GetRequiredService<ILogger<LoopStoreErrorsAttribute>>()
                .LogError(context.Exception, "Loop database error");
        }
        else if (context.Exception is not LoopStoreUnavailableException)
        {
            return; // the store already logged the reason of a LoopStoreUnavailableException
        }

        context.Result = new ObjectResult(new ProblemDetails
        {
            Status = StatusCodes.Status503ServiceUnavailable,
            Title = "Loop database unavailable",
            Detail = context.Exception.Message,
        })
        {
            StatusCode = StatusCodes.Status503ServiceUnavailable,
        };
        context.ExceptionHandled = true;
    }
}
